# purchases/models.py
from django.db import models, transaction
from django.conf import settings
from decimal import Decimal
from django.db.models import F, Sum
# from django.core.exceptions import ValidationError
from rest_framework.exceptions import ValidationError
from apps.core.models import BaseModel, CompanyAwareModel
from apps.suppliers.models import Supplier, SupplierLedgerEntry, SupplierLedger
from apps.product.models import Product, UnitOfMeasure
from apps.inventory.models import StockLedgerEntry, Warehouse, Stock
from apps.accounting.models import Tax
from django.utils import timezone
from decimal import ROUND_HALF_UP
from django.contrib.contenttypes.fields import GenericRelation
from apps.attachments.models import Attachment
from apps.purchases.utils.invoice_number import generate_purchase_invoice_number
from apps.purchases.services import get_invoice_outstanding, get_supplier_outstanding
from apps.purchases.utils.grn_number import generate_grn_number
from apps.purchases.utils.return_number import generate_return_number
from apps.purchases.utils.debit_note_number import generate_debit_note_number

# --------------------------
# Purchase Order
# --------------------------
class PurchaseOrder(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("approved", "Approved"),
        ("ordered", "Ordered"),
        ("partially_received", "Partially Received"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    )

    SOURCE_CHOICES = (
        ("manual", "Manual"),
        ("sales_order", "Sales Order"),
        ("proforma_invoice", "Proforma Invoice"),
        ("job_work", "Job Work Order"),
    )

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchase_orders")
    order_number = models.CharField(max_length=50, unique=True, blank=True)
    order_date = models.DateField(auto_now_add=True)
    expected_delivery = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="manual")
    source_sales_order = models.ForeignKey(
        'sales.SalesOrder', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='generated_purchase_orders'
    )
    source_proforma_invoice = models.ForeignKey(
        'sales.ProformaInvoice', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='purchase_orders'
    )
    source_job_work_order = models.ForeignKey(
        'jobwork.JobWorkOrder', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='purchase_orders'
    )
    remarks = models.TextField(blank=True)

    # -----------------------------
    # Billing & Shipping Addresses
    # -----------------------------
    billing_name = models.CharField(max_length=255, blank=True)
    billing_address_line1 = models.CharField(max_length=255, blank=True)
    billing_address_line2 = models.CharField(max_length=255, blank=True)
    billing_city = models.CharField(max_length=100, blank=True)
    billing_state = models.CharField(max_length=100, blank=True)
    billing_country = models.CharField(max_length=100, blank=True)
    billing_postal_code = models.CharField(max_length=20, blank=True)
    billing_gst_no = models.CharField(max_length=20, blank=True)

    shipping_name = models.CharField(max_length=255, blank=True)
    shipping_address_line1 = models.CharField(max_length=255, blank=True)
    shipping_address_line2 = models.CharField(max_length=255, blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    shipping_state = models.CharField(max_length=100, blank=True)
    shipping_country = models.CharField(max_length=100, blank=True)
    shipping_postal_code = models.CharField(max_length=20, blank=True)
    shipping_gst_no = models.CharField(max_length=20, blank=True)

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_purchase_orders"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_remarks = models.TextField(blank=True)  # ✅ NEW FIELD
    attachments = GenericRelation(Attachment)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="purchaseorders",
    )

    class Meta:
        db_table = "purchase_orders"
        ordering = ["-order_date"]

    def __str__(self):
        return self.order_number


class PurchaseOrderItem(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    rate = models.DecimalField(max_digits=15, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, blank=True, null=True)
    taxes = models.ManyToManyField(Tax, blank=True, related_name='po_items')
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal('0'))

    def save(self, *args, **kwargs):
        self.amount = self.quantity * self.rate
        super().save(*args, **kwargs)

        total_tax = Decimal("0.00")
        for tax in self.taxes.all():
            if tax.is_compound:
                total_tax += (self.amount + total_tax) * (tax.rate / Decimal("100"))
            else:
                total_tax += self.amount * (tax.rate / Decimal("100"))
        total_tax = total_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if self.tax_amount != total_tax:
            self.tax_amount = total_tax
            super().save(update_fields=["tax_amount"])

    class Meta:
        db_table = "purchase_order_items"
        unique_together = ("purchase_order", "product", "uom")


    @property
    def scheduled_quantity(self):
        return (
            self.delivery_schedules.aggregate(
                total=models.Sum("quantity")
            )["total"] or Decimal("0")
        )

    @property
    def unscheduled_quantity(self):
        return self.quantity - self.scheduled_quantity

    @property
    def received_quantity(self):
        from apps.purchases.models import GoodsReceiptNoteItem
        return (
            GoodsReceiptNoteItem.objects.filter(
                grn__purchase_order=self.purchase_order,
                product=self.product,
                uom=self.uom,
                grn__status__in=["received", "invoiced"],  # ✅ include both statuses
            ).aggregate(total=models.Sum("quantity_received"))["total"]
            or Decimal("0")
        )

    @property
    def remaining_quantity(self):
        return self.quantity - self.received_quantity

class PurchaseOrderDeliverySchedule(models.Model):
    purchase_order_item = models.ForeignKey(
        PurchaseOrderItem,
        on_delete=models.CASCADE,
        related_name="delivery_schedules"
    )
    expected_date = models.DateField()
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = "po_delivery_schedules"
        ordering = ["expected_date"]

    def __str__(self):
        return f"{self.purchase_order_item} - {self.expected_date}"

    # ✅ ADD IT HERE
    def clean(self):
        total = (
            PurchaseOrderDeliverySchedule.objects.filter(
                purchase_order_item=self.purchase_order_item
            )
            .exclude(id=self.id)
            .aggregate(total=models.Sum("quantity"))["total"]
            or Decimal("0")
        )

        if total + self.quantity > self.purchase_order_item.quantity:
            raise ValidationError("Scheduled quantity exceeds ordered quantity")

# --------------------------
# Goods Receipt Note
# --------------------------
class GoodsReceiptNote(CompanyAwareModel, models.Model):
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("received", "Received"),
        ("approved", "Approved"),
        ("cancelled", "Cancelled"),
        ("invoiced", "Invoiced"),
    )

    grn_number = models.CharField(max_length=50, unique=True, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT)
    department = models.ForeignKey(
        "inventory.Department",
        null=True, blank=True,
        on_delete=models.PROTECT,
        related_name="grns",
    )
    received_date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    remarks = models.TextField(blank=True)

    supplier_invoice_number = models.CharField(
        max_length=100, blank=True, null=True
    )
    supplier_invoice_date = models.DateField(blank=True, null=True)
    supplier_invoice_attachment = models.FileField(
        upload_to="supplier_invoices/",
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_created_by"
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_updated_by"
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_grns",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    attachments = GenericRelation(Attachment)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="goodsreceiptnotes",
    )

    class Meta:
        db_table = "goods_receipt_notes"

    def __str__(self):
        return self.grn_number

    @property
    def is_invoiced(self):
        return self.invoices.exists()

    @property
    def is_fully_invoiced(self):
        for item in self.items.all():
            if item.remaining_invoice_quantity > 0:
                return False
        return True

    def save(self, *args, **kwargs):
        if not self.grn_number:
            self.grn_number = generate_grn_number(GoodsReceiptNote)
        super().save(*args, **kwargs)

    @transaction.atomic
    def confirm_receipt(self, user=None):
        # ── STEP 1: Lock this GRN row for the transaction's lifetime ────────
        # Any concurrent confirm request for the same GRN will block here
        # until we commit or roll back, making double-processing impossible.
        locked = (
            GoodsReceiptNote.objects
            .select_for_update()
            .get(pk=self.pk)
        )

        # Idempotency: a second call after a successful confirm is a no-op.
        if locked.status == "received":
            return

        if locked.status == "cancelled":
            raise ValidationError("Cancelled GRN cannot be confirmed.")

        if not locked.purchase_order_id:
            raise ValidationError("Purchase Order is required to confirm GRN.")

        # ── STEP 2: Fetch GRN items once with related objects pre-loaded ────
        # Avoids N+1 queries; the list is reused across validation and writes.
        grn_items = list(
            self.items.select_related("product", "uom").all()
        )

        if not grn_items:
            raise ValidationError("Cannot confirm GRN with no items.")

        # ── STEP 3: Lock all relevant PO items in consistent pk order ───────
        # Ordering by pk means every concurrent transaction acquires these
        # row-locks in the same sequence, which eliminates deadlock risk.
        # A single query replaces N per-item select_for_update calls.
        po_items_qs = (
            locked.purchase_order.items
            .filter(
                product_id__in=[i.product_id for i in grn_items],
                uom_id__in=[i.uom_id for i in grn_items],
            )
            .select_related("product", "uom")
            .select_for_update()
            .order_by("pk")
        )
        po_item_map = {
            (poi.product_id, poi.uom_id): poi
            for poi in po_items_qs  # evaluates the queryset, acquiring all locks
        }

        # ── STEP 4: Pre-compute already-received quantities in one query ────
        # Replaces the N+1 of calling po_item.remaining_quantity (a property
        # that fires a DB query) for every item inside the validation loop.
        received_agg = (
            GoodsReceiptNoteItem.objects
            .filter(
                grn__purchase_order_id=locked.purchase_order_id,
                grn__status__in=["received", "approved", "invoiced"],
                product_id__in=[i.product_id for i in grn_items],
                uom_id__in=[i.uom_id for i in grn_items],
            )
            .values("product_id", "uom_id")
            .annotate(total=Sum("quantity_received"))
        )
        received_map = {
            (row["product_id"], row["uom_id"]): row["total"]
            for row in received_agg
        }

        # ── STEP 5: Validate every item — all checks before any writes ──────
        # Fail fast and atomically: if any item is invalid the whole confirm
        # is rejected and no stock or ledger rows are written.
        for item in grn_items:
            if item.quantity_received <= 0:
                raise ValidationError(
                    f"Invalid quantity for {item.product.name}."
                )

            po_item = po_item_map.get((item.product_id, item.uom_id))
            if not po_item:
                raise ValidationError(
                    f"{item.product.name} not found in Purchase Order."
                )

            already_received = received_map.get(
                (item.product_id, item.uom_id), Decimal("0")
            )
            remaining = po_item.quantity - already_received

            if item.quantity_received > remaining:
                raise ValidationError(
                    f"Cannot receive {item.quantity_received} of "
                    f"{item.product.name}. Remaining: {remaining}."
                )

        # ── STEP 6: Atomically increment stock via F() expressions ──────────
        # F("quantity") + n  translates to the single SQL statement:
        #   UPDATE stock SET quantity = quantity + n WHERE id = X
        # This is atomic at the DB engine level — no read-modify-write race.
        # We also pass company explicitly to satisfy multi-tenant constraints.
        ledger_entries = []

        for item in grn_items:
            stock, _ = Stock.objects.get_or_create(
                product=item.product,
                warehouse=self.warehouse,
                uom=item.uom,
                defaults={
                    "quantity": Decimal("0"),
                    "company": self.company,
                },
            )
            # Atomic increment — safe even if another transaction touches
            # this stock row for a different reason (e.g. adjustment).
            Stock.objects.filter(pk=stock.pk).update(
                quantity=F("quantity") + item.quantity_received
            )

            po_item_for_ledger = po_item_map.get((item.product_id, item.uom_id))
            ledger_price = item.grn_price or (po_item_for_ledger.rate if po_item_for_ledger else None)
            ledger_entries.append(
                StockLedgerEntry(
                    product=item.product,
                    warehouse=self.warehouse,
                    department=self.department,
                    transaction_type="GRN",
                    quantity_in=item.quantity_received,
                    quantity_out=Decimal("0"),
                    uom=item.uom,
                    unit_price=ledger_price,
                    reference=f"GRN {self.grn_number}",
                    transaction_date=self.received_date,
                    batch=item.batch_lot or "",
                    created_by=user,
                    company=self.company,
                )
            )

        # One bulk INSERT instead of N separate INSERT statements.
        StockLedgerEntry.objects.bulk_create(ledger_entries)

        # ── STEP 7a: Create GRNEntry records for department-level tracking ───
        from apps.inventory.models import GRNEntry
        grn_entries = []
        for item in grn_items:
            po_item = po_item_map.get((item.product_id, item.uom_id))
            effective_price = item.grn_price or (po_item.rate if po_item else None)
            total_val = (item.quantity_received * effective_price) if effective_price else None
            grn_entries.append(
                GRNEntry(
                    company=self.company,
                    grn_number=self.grn_number,
                    warehouse=self.warehouse,
                    department=self.department,
                    supplier=self.supplier,
                    product=item.product,
                    batch_lot=item.batch_lot or "",
                    qty=item.quantity_received,
                    net_weight=item.net_weight,
                    uom=item.uom,
                    grn_price=effective_price,
                    total_value=total_val,
                    entry_date=self.received_date,
                    created_by=user,
                )
            )
        GRNEntry.objects.bulk_create(grn_entries)

        # ── STEP 8: Mark GRN as received and sync self for callers ──────────
        self.status = "received"
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=["status", "approved_by", "approved_at"])

    @transaction.atomic
    def approve_grn(self, user=None):
        locked = (
            GoodsReceiptNote.objects
            .select_for_update()
            .get(pk=self.pk)
        )
        if locked.status == "approved":
            return  # idempotent
        if locked.status != "received":
            raise ValidationError("Only received GRNs can be approved.")
        locked.status = "approved"
        locked.approved_by = user
        locked.approved_at = timezone.now()
        locked.save(update_fields=["status", "approved_by", "approved_at"])

    @transaction.atomic
    def cancel_receipt(self, user=None):
        # ── STEP 1: Lock this GRN row for the transaction's lifetime ────────
        # Prevents a concurrent cancel or confirm from racing with this call.
        locked = (
            GoodsReceiptNote.objects
            .select_for_update()
            .get(pk=self.pk)
        )

        if locked.status not in ("received", "approved"):
            raise ValidationError("Only received or approved GRNs can be cancelled.")

        # Re-read is_invoiced inside the lock so we can't miss a concurrent
        # invoice creation that would have started between the view and here.
        if locked.invoices.exists():
            raise ValidationError(
                "Cannot cancel GRN because an invoice already exists."
            )

        # ── STEP 2: Fetch items once with related objects ────────────────────
        grn_items = list(
            self.items.select_related("product", "uom").all()
        )

        # ── STEP 3: Lock stock rows and validate before any writes ───────────
        # Locking in a deterministic order (pk) prevents deadlocks when
        # multiple cancellations touch overlapping products concurrently.
        # We must read the current quantity to validate sufficiency, so
        # select_for_update() is required — F() alone cannot do the check.
        stock_map = {}
        for item in sorted(grn_items, key=lambda i: i.product_id):
            stock = (
                Stock.objects
                .select_for_update()
                .filter(
                    product=item.product,
                    warehouse=self.warehouse,
                    uom=item.uom,
                )
                .first()
            )

            if not stock or stock.quantity < item.quantity_received:
                raise ValidationError(
                    f"Insufficient stock to reverse {item.product.name}. "
                    f"Available: {stock.quantity if stock else 0}, "
                    f"Required: {item.quantity_received}."
                )

            stock_map[item.product_id] = stock

        # ── STEP 4: Atomically decrement stock via F() expressions ──────────
        # select_for_update() above guarantees no other writer touches these
        # rows between our sufficiency check and the UPDATE below.
        # F("quantity") - n is still used so the SQL is explicit and avoids
        # any stale Python value being written back.
        ledger_entries = []

        for item in grn_items:
            Stock.objects.filter(pk=stock_map[item.product_id].pk).update(
                quantity=F("quantity") - item.quantity_received
            )

            ledger_entries.append(
                StockLedgerEntry(
                    product=item.product,
                    warehouse=self.warehouse,
                    department=self.department,
                    transaction_type="ADJUSTMENT",
                    quantity_in=Decimal("0"),
                    quantity_out=item.quantity_received,
                    uom=item.uom,
                    reference=f"GRN Cancelled {self.grn_number}",
                    transaction_date=self.received_date,
                    created_by=user,
                    company=self.company,
                )
            )

        # One bulk INSERT instead of N separate INSERT statements.
        StockLedgerEntry.objects.bulk_create(ledger_entries)

        # ── STEP 5: Mark GRN as cancelled and sync self for callers ─────────
        self.status = "cancelled"
        self.save(update_fields=["status"])

class GoodsReceiptNoteItem(models.Model):
    grn = models.ForeignKey(
        GoodsReceiptNote, on_delete=models.CASCADE, related_name="items"
    )
    product           = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity_received = models.DecimalField(max_digits=15, decimal_places=4)
    net_weight        = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    uom               = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    grn_price         = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    batch_lot         = models.CharField(max_length=100, blank=True)

    class Meta:
        db_table = "goods_receipt_note_items"
        unique_together = ("grn", "product", "uom")

    @property
    def invoiced_quantity(self):
        from apps.purchases.models import PurchaseInvoiceItem
        return (
            PurchaseInvoiceItem.objects.filter(
                purchase_invoice__grn=self.grn,
                product=self.product,
                uom=self.uom,
            ).aggregate(total=models.Sum("quantity"))["total"]
            or Decimal("0")
        )

    @property
    def remaining_invoice_quantity(self):
        return self.quantity_received - self.invoiced_quantity

# --------------------------
# Purchase Invoice
# --------------------------
class PurchaseInvoice(CompanyAwareModel, BaseModel):
    # 🔹 Amount tolerance constant (2%)
    INVOICE_AMOUNT_TOLERANCE = Decimal("0.02")

    PAYMENT_STATUS_CHOICES = (
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    )
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("verified", "Verified"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("cancelled", "Cancelled"),
    )
    invoice_number = models.CharField(max_length=50, unique=True, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True)
    invoice_date = models.DateField(
        default=timezone.now,  # automatically sets today
        null=False,
        blank=False
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="draft"
    )
    remarks = models.TextField(blank=True)

    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)
    charges_total = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)
    grand_total = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)

    grn = models.ForeignKey(
        GoodsReceiptNote,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoices",
    )

     # CLIENT REQUIREMENT
    supplier_invoice_number = models.CharField(max_length=100, null=True, blank=True)
    supplier_invoice_date = models.DateField(null=True, blank=True)
    supplier_invoice_amount = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True, blank=True
    )

    # verification
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_purchase_invoices"
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_remarks = models.TextField(blank=True, null=True)

    # approval
    payment_approval_status = models.CharField(
        max_length=20, choices=PAYMENT_STATUS_CHOICES, default="pending"
    )
    payment_approved_at = models.DateTimeField(null=True, blank=True)
    payment_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_purchase_invoices"
    )
    # payment_approved_by = models.ForeignKey(
    #     settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="approved_invoices"
    # )
    payment_approval_remarks = models.TextField(blank=True, null=True)

    # re-approval (after rejection)
    reapproval_remarks = models.TextField(blank=True, null=True)
    reapproved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="reapproved_purchase_invoices"
    )
    reapproved_at = models.DateTimeField(null=True, blank=True)

    payment_status = models.CharField(
        max_length=20,
        choices=(
            ("paid", "Paid"),
            ("partially_paid", "Partially Paid"),
            ("unpaid", "Unpaid"),
        ),
        default="unpaid",
        db_index=True  # 🔥 IMPORTANT for fast filtering
    )
    paid_amount_cached = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    attachments = GenericRelation(Attachment)

    round_off = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,  # allow NULL in DB
        blank=True,
        editable=False
    )
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="purchaseinvoices",
    )

    class Meta:
        db_table = "purchase_invoices"
        ordering = ['-created_at']  # default: latest first

    constraints = [
        models.UniqueConstraint(
            fields=["supplier", "supplier_invoice_number"],
            name="unique_supplier_invoice_number"
        )
    ]

    def __str__(self):
        return self.invoice_number

    @property
    def paid_amount(self):
        total = self.payments.aggregate(total=models.Sum("amount"))["total"]
        return total or Decimal("0.00")

    @property
    def pending_amount(self):
        return self.grand_total - self.paid_amount

    @property
    def outstanding_amount(self):
        return self.grand_total - self.paid_amount

    # @property
    # def payment_status(self):
    #     outstanding = self.outstanding_amount
    #     if outstanding <= 0:
    #         return "paid"
    #     elif outstanding < self.grand_total:
    #         return "partially_paid"
    #     return "unpaid"

    def clean(self):
        existing = PurchaseInvoice.objects.filter(
            supplier=self.supplier,
            supplier_invoice_number=self.supplier_invoice_number
        ).exclude(pk=self.pk)

        if existing.exists():
            raise ValidationError({
                "supplier_invoice_number":
                "This supplier invoice number already exists for this supplier."
            })

    def update_payment_status(self):
        paid = self.paid_amount_cached or Decimal("0.00")
        total = self.grand_total or Decimal("0.00")

        if paid >= total:
            self.payment_status = "paid"
        elif paid > 0:
            self.payment_status = "partially_paid"
        else:
            self.payment_status = "unpaid"

    def save(self, *args, **kwargs):
        if not self.invoice_number:
            self.invoice_number = generate_purchase_invoice_number(PurchaseInvoice)
        super().save(*args, **kwargs)


    @transaction.atomic
    def recalc_totals(self):
        """
        Recalculate:
        - total_amount  : sum of item amounts (excl. tax)
        - tax_amount    : item taxes + taxable-charge taxes
        - charges_total : net of additions minus deductions (excl. tax)
        - round_off
        - grand_total   : total_amount + tax_amount + charges_total + round_off
        """

        # ----------------------------
        # 1. ITEMS TOTALS
        # ----------------------------
        items_agg = self.items.aggregate(
            total_amount=Sum("amount"),
            tax_amount=Sum("tax_amount")
        )

        total_amount = items_agg["total_amount"] or Decimal("0.00")
        item_tax_amount = items_agg["tax_amount"] or Decimal("0.00")

        # ----------------------------
        # 2. RECALCULATE CHARGES
        #    - For percentage charges, base is total_amount + item_tax_amount
        #    - For taxable charges, calculate and accumulate their tax
        #    - charges_total = net addition/deduction amounts (excl. charge tax)
        # ----------------------------
        base_amount = total_amount + item_tax_amount

        additions = Decimal("0.00")
        deductions = Decimal("0.00")
        charge_tax_amount = Decimal("0.00")

        for charge in self.charges.prefetch_related("taxes").all():
            # Recalculate charge base amount
            if charge.calculation_type == "percentage":
                charge.amount = (base_amount * charge.rate) / Decimal("100")
            else:
                charge.amount = charge.rate

            # Compute tax on this charge
            charge_running_tax = Decimal("0.00")
            if charge.taxable:
                for tax in charge.taxes.all():
                    if tax.is_compound:
                        charge_running_tax += (charge.amount + charge_running_tax) * (tax.rate / Decimal("100"))
                    else:
                        charge_running_tax += charge.amount * (tax.rate / Decimal("100"))

            charge.tax_amount = charge_running_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            charge.total_amount = (charge.amount + charge.tax_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            charge.save(update_fields=["amount", "tax_amount", "total_amount"])

            if charge.charge_type == "addition":
                additions += charge.amount
            else:
                deductions += charge.amount

            # Accumulate net charge tax for invoice-level tax_amount
            # Addition charges add their tax; deduction charges subtract it
            if charge.taxable:
                if charge.charge_type == "addition":
                    charge_tax_amount += charge_running_tax
                else:
                    charge_tax_amount -= charge_running_tax

        charges_total = additions - deductions

        # ----------------------------
        # 3. COMBINED TAX & TOTAL
        # ----------------------------
        tax_amount = (item_tax_amount + charge_tax_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        exact_total = total_amount + tax_amount + charges_total

        # ----------------------------
        # 4. ROUND OFF (Rs.1 Tally style)
        # ----------------------------
        rounded_total = exact_total.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        round_off = rounded_total - exact_total

        # ----------------------------
        # 5. SAVE FINAL VALUES
        # ----------------------------
        self.total_amount = total_amount
        self.tax_amount = tax_amount
        self.charges_total = charges_total
        self.round_off = round_off
        self.grand_total = rounded_total

        super().save(update_fields=[
            "total_amount",
            "tax_amount",
            "charges_total",
            "round_off",
            "grand_total"
        ])
    @transaction.atomic
    def update_stock(self):
        """
        Add stock and create stock ledger entries.
        Safe to call multiple times (won't duplicate).
        """

        default_warehouse, _ = Warehouse.objects.get_or_create(
            name="Raw Material Warehouse"
        )

        for item in self.items.all():

            # Update Stock Quantity
            stock, _ = Stock.objects.get_or_create(
                product=item.product,
                warehouse=default_warehouse,
                uom=item.uom,
                defaults={"quantity": Decimal("0.00")},
            )

            # Prevent double addition:
            existing_entry = StockLedgerEntry.objects.filter(
                reference=f"Purchase Invoice #{self.invoice_number}",
                product=item.product,
                warehouse=default_warehouse,
            ).first()

            if not existing_entry:
                stock.quantity += item.quantity
                stock.save(update_fields=["quantity"])

                StockLedgerEntry.objects.create(
                    product=item.product,
                    warehouse=default_warehouse,
                    quantity_in=item.quantity,
                    quantity_out=Decimal("0.00"),
                    uom=item.uom,
                    reference=f"Purchase Invoice #{self.invoice_number}",
                    created_by=self.created_by,
                )

    @transaction.atomic
    def update_supplier_ledger(self):
        """
        Create or update supplier ledger entry for invoice.
        Safe to call multiple times.
        """

        ledger, _ = SupplierLedger.objects.get_or_create(
            supplier=self.supplier
        )

        SupplierLedgerEntry.objects.update_or_create(
            ledger=ledger,
            reference_id=self.id,
            entry_type="invoice",
            defaults={
                "reference_number": self.invoice_number,
                "entry_date": self.invoice_date,
                "description": f"Purchase Invoice {self.invoice_number}",
                "debit_amount": self.grand_total,
                "credit_amount": Decimal("0.00"),
            },
        )

    def verify_invoice(self, user, verified_remarks = None):
        if self.status != "draft":
            raise ValidationError("Only draft invoices can be verified")

        if not self.supplier_invoice_number:
            raise ValidationError("Supplier invoice number required")

        # if not self.supplier_invoice_attachment:
        #     raise ValidationError("Supplier invoice copy required")

        # 🔹 Amount validation
        # if self.supplier_invoice_amount != self.grand_total:
        #     raise ValidationError(
        #         f"Supplier invoice amount ({self.supplier_invoice_amount})"
        #         f"does not match system invoice total ({self.grand_total})"
        #     )

        # 🔹 Amount tolerance check
        # tolerance = self.grand_total * self.INVOICE_AMOUNT_TOLERANCE

        # difference = abs(self.supplier_invoice_amount - self.grand_total)

        # if difference > tolerance:
        #     raise ValidationError(
        #         f"Supplier invoice amount exceeds tolerance. "
        #         f"System Total: {self.grand_total}, "
        #         f"Supplier Amount: {self.supplier_invoice_amount}"
        #     )

        self.status = "verified"
        self.verified_by = user
        self.verified_at = timezone.now()
        self.verified_remarks = verified_remarks

        self.save(update_fields=[
            "status",
            "verified_by",
            "verified_at",
            "verified_remarks"
        ])

    def approve_for_payment(self, user):
        if self.status != "verified":
            raise ValidationError("Invoice must be verified before approval")

        self.status = "approved"

        self.payment_approved_by = user
        self.payment_approved_at = timezone.now()

        self.save(update_fields=[
            "status",
            "payment_approved_by",
            "payment_approved_at"
        ])

    @transaction.atomic
    def cancel_invoice(self, user=None):
        """
        Safely cancel invoice:
        - Only draft/verified invoices can be cancelled
        - Reverse supplier ledger
        - Reverse stock if updated
        """
        if self.status not in ["draft", "verified"]:
            raise ValidationError(
                "Only draft or verified invoices can be cancelled"
            )

        # Reverse stock ledger entries linked to this invoice
        stock_entries = StockLedgerEntry.objects.filter(
            reference=f"Purchase Invoice #{self.invoice_number}"
        )

        for entry in stock_entries.select_for_update():
            stock = Stock.objects.filter(
                product=entry.product,
                warehouse=entry.warehouse,
                uom=entry.uom
            ).select_for_update().first()

            if stock and stock.quantity >= entry.quantity_in:
                stock.quantity -= entry.quantity_in
                stock.save(update_fields=["quantity"])
            else:
                raise ValidationError(
                    f"Cannot reverse stock for {entry.product.name}, insufficient quantity"
                )

            # Log reversal
            StockLedgerEntry.objects.create(
                product=entry.product,
                warehouse=entry.warehouse,
                quantity_in=0,
                quantity_out=entry.quantity_in,
                uom=entry.uom,
                reference=f"Purchase Invoice Cancelled #{self.invoice_number}",
                created_by=user,
            )

        # Reverse supplier ledger
        SupplierLedgerEntry.objects.filter(
            entry_type="invoice",
            reference_id=self.id
        ).delete()

        # Finally, mark invoice as cancelled
        self.status = "cancelled"
        self.save(update_fields=["status"])

class PurchaseInvoiceItem(models.Model):
    purchase_invoice = models.ForeignKey(PurchaseInvoice, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    rate = models.DecimalField(max_digits=15, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, blank=True, null=True)

    # Tax fields
    taxes = models.ManyToManyField(Tax, blank=True)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "purchase_invoice_items"
        unique_together = ("purchase_invoice", "product", "uom")

    def clean(self):
        if self.purchase_invoice.grn:
            grn_item = self.purchase_invoice.grn.items.filter(
                product=self.product,
                uom=self.uom
            ).first()

            if not grn_item:
                raise ValidationError("Item not received in GRN")

            if self.quantity > grn_item.remaining_invoice_quantity:
                raise ValidationError(
                    f"Invoice qty exceeds received qty. "
                    f"Remaining: {grn_item.remaining_invoice_quantity}"
                )

    def save(self, *args, **kwargs):
        # Base amount
        self.amount = self.quantity * self.rate
        super().save(*args, **kwargs)

        # Calculate tax after saving to access M2M
        total_tax = Decimal("0.00")
        for tax in self.taxes.all():
            if tax.is_compound:
                total_tax += (self.amount + total_tax) * (tax.rate / Decimal("100"))
            else:
                total_tax += self.amount * (tax.rate / Decimal("100"))

        total_tax = total_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if self.tax_amount != total_tax:
            self.tax_amount = total_tax
            super().save(update_fields=["tax_amount"])


class PurchaseInvoiceCharge(models.Model):
    CHARGE_TYPE = (
        ("addition", "Addition"),
        ("deduction", "Deduction"),
    )

    CALCULATION_TYPE = (
        ("fixed", "Fixed"),
        ("percentage", "Percentage"),
    )

    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.CASCADE,
        related_name="charges"
    )

    name = models.CharField(max_length=255)
    charge_type = models.CharField(max_length=20, choices=CHARGE_TYPE)
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE)

    rate = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    taxable = models.BooleanField(default=False)
    taxes = models.ManyToManyField(Tax, blank=True)

    # Tax on this charge (0 if taxable=False)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    # amount + tax_amount (gross value of this charge)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "purchase_invoice_charges"

    def save(self, *args, **kwargs):
        if self.rate:
            self.rate = Decimal(str(self.rate))
        super().save(*args, **kwargs)


# --------------------------
# Purchase Payment
# --------------------------
class PurchasePayment(models.Model):
    PAYMENT_MODES = (
        ("cash", "Cash"),
        ("bank", "Bank Transfer"),
        ("debit_note", "Debit Note"),
    )

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    payment_date = models.DateField()
    payment_mode = models.CharField(max_length=50, choices=PAYMENT_MODES)
    amount = models.DecimalField(max_digits=15, decimal_places=2, help_text="Actual cash paid to vendor")
    tds_amount = models.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0.00"),
        help_text="TDS deducted at source (settles invoice but is not paid to vendor)"
    )
    reference_number = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )

    # ✅ Link to invoice (optional)
    invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.CASCADE,
        related_name='payments',  # <-- this is what allows invoice.payments
        null=True,
        blank=True
    )
    # Debit note applied as payment (optional; mutually exclusive with cash/bank mode)
    debit_note = models.ForeignKey(
        'DebitNote',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='applications',
    )
    attachments = GenericRelation(Attachment)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="purchasepayments",
    )

    class Meta:
        db_table = "purchase_payments"

    def __str__(self):
        return f"{self.supplier.name} - {self.amount}"

    def clean(self):
        tds = self.tds_amount or Decimal("0.00")
        total_settlement = self.amount + tds

        if self.payment_mode == "debit_note":
            if not self.debit_note:
                raise ValidationError("A debit note must be specified for debit_note payment mode.")
            if self.debit_note.status != "approved":
                raise ValidationError("Only approved debit notes can be applied as payment.")
            if self.debit_note.supplier_id != self.supplier_id:
                raise ValidationError("Debit note supplier must match payment supplier.")
            if self.amount > self.debit_note.available_amount:
                raise ValidationError(
                    f"Amount exceeds debit note available balance ({self.debit_note.available_amount})."
                )
            if self.invoice and total_settlement > self.invoice.outstanding_amount:
                raise ValidationError("Amount exceeds invoice outstanding.")
        elif self.invoice:
            if self.invoice.status != "verified":
                raise ValidationError("Invoice must be verified before payment")
            if self.invoice.payment_approval_status != "approved":
                raise ValidationError("Invoice must be approved before payment")
            if total_settlement > self.invoice.outstanding_amount:
                raise ValidationError(
                    f"Payment (cash ₹{self.amount} + TDS ₹{tds}) exceeds outstanding ({self.invoice.outstanding_amount})"
                )
    # ✅ Reusable method to sync invoice
    def update_invoice_payment(self):
        if not self.invoice:
            return

        invoice = self.invoice

        # Total settled = cash payments + TDS withheld (both reduce the outstanding)
        total_paid = sum(
            (p.amount + (p.tds_amount or Decimal("0.00")))
            for p in invoice.payments.all()
        ) or Decimal("0.00")

        invoice.paid_amount_cached = total_paid
        invoice.update_payment_status()
        invoice.save(update_fields=["paid_amount_cached", "payment_status"])

    # ✅ Save (create + update)
    @transaction.atomic
    def save(self, *args, **kwargs):
        self.full_clean()
        is_new = self._state.adding

        super().save(*args, **kwargs)

        # 🔹 Ledger entry — skip for debit_note mode (DN approval already created the credit entry)
        if is_new and self.payment_mode != "debit_note":
            ledger, _ = SupplierLedger.objects.get_or_create(
                supplier=self.supplier
            )

            SupplierLedgerEntry.objects.update_or_create(
                ledger=ledger,
                entry_type="payment",
                reference_id=self.id,
                defaults={
                    "reference_number": self.reference_number or f"PAY-{self.id}",
                    "entry_date": self.payment_date,
                    "description": (
                        f"Payment via {self.payment_mode}"
                        + (f" (TDS: ₹{self.tds_amount})" if self.tds_amount else "")
                    ),
                    "debit_amount": 0,
                    "credit_amount": self.amount,  # Only cash paid credited to supplier ledger
                },
            )

        # 🔹 Always update invoice (important for updates too)
        self.update_invoice_payment()

    # ✅ Delete
    @transaction.atomic
    def delete(self, *args, **kwargs):
        invoice = self.invoice
        super().delete(*args, **kwargs)

        if invoice:
            total_paid = sum(
                (p.amount + (p.tds_amount or Decimal("0.00")))
                for p in invoice.payments.all()
            ) or Decimal("0.00")

            invoice.paid_amount_cached = total_paid
            invoice.update_payment_status()
            invoice.save(update_fields=["paid_amount_cached", "payment_status"])


# --------------------------
# Purchase Return
# --------------------------
class PurchaseReturn(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("confirmed", "Confirmed"),
        ("cancelled", "Cancelled"),
    )

    return_number = models.CharField(max_length=50, unique=True, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchase_returns")
    grn = models.ForeignKey(
        GoodsReceiptNote, on_delete=models.PROTECT, null=True, blank=True, related_name="returns"
    )
    invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.PROTECT, null=True, blank=True, related_name="returns"
    )
    warehouse = models.ForeignKey(
        "inventory.Warehouse", on_delete=models.PROTECT, null=True, blank=True
    )
    return_date = models.DateField(default=timezone.now)
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    remarks = models.TextField(blank=True)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="purchase_returns_created"
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="purchase_returns_confirmed"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="purchasereturns",
    )

    class Meta:
        db_table = "purchase_returns"
        ordering = ["-id"]

    def __str__(self):
        return self.return_number

    def save(self, *args, **kwargs):
        if not self.return_number:
            self.return_number = generate_return_number(PurchaseReturn)
        if not self.warehouse and self.grn_id:
            self.warehouse = self.grn.warehouse
        super().save(*args, **kwargs)

    @transaction.atomic
    def confirm_return(self, user=None):
        locked = PurchaseReturn.objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise ValidationError("Only draft returns can be confirmed.")

        items = list(self.items.select_related("product", "uom").all())
        if not items:
            raise ValidationError("Cannot confirm a return with no items.")

        warehouse = self.warehouse or (self.grn.warehouse if self.grn else None)
        if not warehouse:
            raise ValidationError("A warehouse is required to confirm the return.")

        # Fail-fast: validate stock before any writes
        stock_map = {}
        for item in sorted(items, key=lambda i: (i.product_id, i.uom_id)):
            stock = (
                Stock.objects
                .select_for_update()
                .filter(product=item.product, warehouse=warehouse, uom=item.uom)
                .first()
            )
            if not stock or stock.quantity < item.quantity:
                avail = stock.quantity if stock else Decimal("0")
                raise ValidationError(
                    f"Insufficient stock for {item.product.name}. "
                    f"Available: {avail}, Required: {item.quantity}."
                )
            stock_map[(item.product_id, item.uom_id)] = stock

        ledger_entries = []
        total = Decimal("0.00")
        for item in items:
            Stock.objects.filter(pk=stock_map[(item.product_id, item.uom_id)].pk).update(
                quantity=F("quantity") - item.quantity
            )
            ledger_entries.append(
                StockLedgerEntry(
                    product=item.product,
                    warehouse=warehouse,
                    transaction_type="RETURN",
                    quantity_in=Decimal("0"),
                    quantity_out=item.quantity,
                    uom=item.uom,
                    unit_price=item.rate,
                    reference=f"Purchase Return {self.return_number}",
                    transaction_date=self.return_date,
                    created_by=user,
                    company=self.company,
                )
            )
            total += item.amount

        StockLedgerEntry.objects.bulk_create(ledger_entries)

        supplier_ledger, _ = SupplierLedger.objects.get_or_create(supplier=self.supplier)
        SupplierLedgerEntry.objects.create(
            ledger=supplier_ledger,
            entry_type="credit_note",
            reference_id=self.id,
            reference_number=self.return_number,
            entry_date=self.return_date,
            description=f"Purchase Return {self.return_number}",
            debit_amount=total,
            credit_amount=Decimal("0.00"),
        )

        self.status = "confirmed"
        self.total_amount = total
        self.confirmed_by = user
        self.confirmed_at = timezone.now()
        self.save(update_fields=["status", "total_amount", "confirmed_by", "confirmed_at"])

    @transaction.atomic
    def cancel_return(self, user=None):
        locked = PurchaseReturn.objects.select_for_update().get(pk=self.pk)
        if locked.status != "confirmed":
            raise ValidationError("Only confirmed returns can be cancelled.")

        if hasattr(self, "debit_note") and self.debit_note and self.debit_note.status == "approved":
            raise ValidationError("Cannot cancel return: linked debit note is already approved.")

        items = list(self.items.select_related("product", "uom").all())
        warehouse = self.warehouse or (self.grn.warehouse if self.grn else None)

        ledger_entries = []
        for item in items:
            stock, _ = Stock.objects.get_or_create(
                product=item.product,
                warehouse=warehouse,
                uom=item.uom,
                defaults={"quantity": Decimal("0"), "company": self.company},
            )
            Stock.objects.filter(pk=stock.pk).update(
                quantity=F("quantity") + item.quantity
            )
            ledger_entries.append(
                StockLedgerEntry(
                    product=item.product,
                    warehouse=warehouse,
                    transaction_type="ADJUSTMENT",
                    quantity_in=item.quantity,
                    quantity_out=Decimal("0"),
                    uom=item.uom,
                    unit_price=item.rate,
                    reference=f"Purchase Return Cancelled {self.return_number}",
                    transaction_date=self.return_date,
                    created_by=user,
                    company=self.company,
                )
            )

        StockLedgerEntry.objects.bulk_create(ledger_entries)

        SupplierLedgerEntry.objects.filter(
            entry_type="credit_note",
            reference_id=self.id,
        ).delete()

        self.status = "cancelled"
        self.save(update_fields=["status"])


class PurchaseReturnItem(BaseModel):
    purchase_return = models.ForeignKey(
        PurchaseReturn, on_delete=models.CASCADE, related_name="items"
    )
    grn_item = models.ForeignKey(
        GoodsReceiptNoteItem, on_delete=models.PROTECT, null=True, blank=True,
        related_name="return_items"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    rate = models.DecimalField(max_digits=15, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, blank=True, null=True)

    class Meta:
        db_table = "purchase_return_items"
        unique_together = ("purchase_return", "product", "uom")

    def save(self, *args, **kwargs):
        self.amount = self.quantity * self.rate
        super().save(*args, **kwargs)


# --------------------------
# Debit Note
# --------------------------
class DebitNote(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("approved", "Approved"),
        ("cancelled", "Cancelled"),
    )
    TYPE_CHOICES = (
        ("standard", "Standard"),
        ("price_adjustment", "Price Adjustment"),
    )

    debit_note_number = models.CharField(max_length=50, unique=True, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="debit_notes")
    purchase_return = models.OneToOneField(
        PurchaseReturn, on_delete=models.PROTECT, null=True, blank=True, related_name="debit_note"
    )
    invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.PROTECT, null=True, blank=True, related_name="debit_notes"
    )
    date = models.DateField(default=timezone.now)
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    debit_note_type = models.CharField(max_length=30, choices=TYPE_CHOICES, default="standard")
    remarks = models.TextField(blank=True)

    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    charges_total = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="debit_notes_created"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="debit_notes_approved"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="debitnotes",
    )

    class Meta:
        db_table = "debit_notes"
        ordering = ["-id"]

    def __str__(self):
        return self.debit_note_number

    def save(self, *args, **kwargs):
        if not self.debit_note_number:
            self.debit_note_number = generate_debit_note_number(DebitNote)
        super().save(*args, **kwargs)

    @property
    def available_amount(self):
        """Grand total minus amount already applied to invoices via PurchasePayment."""
        applied = self.applications.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        return self.grand_total - applied

    def recalc_totals(self):
        items = list(self.items.all())
        total = sum(i.amount or Decimal("0") for i in items)
        tax = sum(i.tax_amount or Decimal("0") for i in items)

        additions = Decimal("0")
        deductions = Decimal("0")
        for charge in self.charges.prefetch_related("taxes").all():
            if charge.calculation_type == "percentage":
                base = (total * charge.rate) / Decimal("100")
            else:
                base = charge.rate
            charge_tax = Decimal("0")
            if charge.taxable:
                for t in charge.taxes.all():
                    charge_tax += base * (t.rate / Decimal("100"))
            charge.amount = base
            charge.tax_amount = charge_tax.quantize(Decimal("0.01"))
            charge.total_amount = (base + charge_tax).quantize(Decimal("0.01"))
            charge.save(update_fields=["amount", "tax_amount", "total_amount"])
            if charge.charge_type == "addition":
                additions += base + charge_tax
            else:
                deductions += base + charge_tax

        charges_total = additions - deductions
        self.total_amount = total
        self.tax_amount = tax
        self.charges_total = charges_total
        self.grand_total = total + tax + charges_total
        self.save(update_fields=["total_amount", "tax_amount", "charges_total", "grand_total"])

    @transaction.atomic
    def approve(self, user=None):
        locked = DebitNote.objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise ValidationError("Only draft debit notes can be approved.")

        self.recalc_totals()

        supplier_ledger, _ = SupplierLedger.objects.get_or_create(supplier=self.supplier)
        SupplierLedgerEntry.objects.create(
            ledger=supplier_ledger,
            entry_type="debit_note",
            reference_id=self.id,
            reference_number=self.debit_note_number,
            entry_date=self.date,
            description=f"Debit Note {self.debit_note_number}",
            debit_amount=Decimal("0.00"),
            credit_amount=self.grand_total,
        )

        self.status = "approved"
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=["status", "approved_by", "approved_at"])

    @transaction.atomic
    def cancel(self, user=None):
        locked = DebitNote.objects.select_for_update().get(pk=self.pk)
        if locked.status not in ("draft", "approved"):
            raise ValidationError("Only draft or approved debit notes can be cancelled.")

        if locked.status == "approved":
            if PurchasePayment.objects.filter(debit_note=self, payment_mode="debit_note").exists():
                raise ValidationError(
                    "Cannot cancel a debit note that has been applied to invoices. "
                    "Please remove the debit note applications first."
                )
            SupplierLedgerEntry.objects.filter(
                entry_type="debit_note",
                reference_id=self.id,
            ).delete()

        self.status = "cancelled"
        self.save(update_fields=["status"])


class DebitNoteItem(BaseModel):
    debit_note = models.ForeignKey(DebitNote, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, null=True, blank=True)
    description = models.CharField(max_length=255, blank=True)
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, null=True, blank=True)
    rate = models.DecimalField(max_digits=15, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, blank=True, null=True)
    taxes = models.ManyToManyField(Tax, blank=True)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "debit_note_items"

    def save(self, *args, **kwargs):
        self.amount = self.quantity * self.rate
        super().save(*args, **kwargs)

        total_tax = Decimal("0.00")
        for tax in self.taxes.all():
            if tax.is_compound:
                total_tax += (self.amount + total_tax) * (tax.rate / Decimal("100"))
            else:
                total_tax += self.amount * (tax.rate / Decimal("100"))

        total_tax = total_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if self.tax_amount != total_tax:
            self.tax_amount = total_tax
            super().save(update_fields=["tax_amount"])


class DebitNoteCharge(models.Model):
    CHARGE_TYPE = (
        ("addition", "Addition"),
        ("deduction", "Deduction"),
    )
    CALCULATION_TYPE = (
        ("fixed", "Fixed"),
        ("percentage", "Percentage"),
    )

    debit_note = models.ForeignKey(DebitNote, on_delete=models.CASCADE, related_name="charges")
    name = models.CharField(max_length=255)
    charge_type = models.CharField(max_length=20, choices=CHARGE_TYPE)
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE)
    rate = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    taxable = models.BooleanField(default=False)
    taxes = models.ManyToManyField(Tax, blank=True)
    tax_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "debit_note_charges"