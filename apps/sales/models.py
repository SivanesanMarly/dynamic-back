from django.db import models, transaction
from django.conf import settings
from django.db.models import Q
from decimal import Decimal

from apps.core.models import BaseModel, CompanyAwareModel
from apps.customers.models import Customer, CustomerLedger, CustomerContact
from apps.product.models import Product, UnitOfMeasure
from apps.inventory.models import Warehouse, Department


# ─────────────────────────────────────────────────────────────
# Customer Item Rate Master
# ─────────────────────────────────────────────────────────────
class CustomerItemRate(CompanyAwareModel, BaseModel):
    """
    Per-customer selling rate for a product+UOM with date-based validity.
    Multiple date-ranged rates can exist for the same customer+product+uom.
    The active rate on a given date is resolved at invoice creation time.
    """
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="item_rates"
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="customer_rates"
    )
    uom = models.ForeignKey(
        UnitOfMeasure, on_delete=models.PROTECT, related_name="customer_rates"
    )
    rate = models.DecimalField(max_digits=15, decimal_places=4)
    effective_from = models.DateField()
    effective_to = models.DateField(
        null=True, blank=True,
        help_text="Leave blank for open-ended validity"
    )
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "customer_item_rates"
        # One rate entry per customer+product+uom+start-date
        constraints = [
            models.UniqueConstraint(
                fields=["company", "customer", "product", "uom", "effective_from"],
                name="unique_customer_item_rate_period"
            )
        ]
        indexes = [
            models.Index(fields=["company", "customer"]),
            models.Index(fields=["company", "product"]),
            models.Index(fields=["effective_from"]),
        ]
        ordering = ["customer", "product", "uom", "-effective_from"]

    def __str__(self):
        return (
            f"{self.customer.name} | {self.product.product_code} "
            f"({self.uom.code}) @ {self.rate}"
        )

    @property
    def is_current(self):
        from django.utils import timezone
        today = timezone.now().date()
        if self.effective_from > today:
            return False
        if self.effective_to and self.effective_to < today:
            return False
        return True

    @property
    def status_label(self):
        from django.utils import timezone
        today = timezone.now().date()
        if self.effective_from > today:
            return "future"
        if self.effective_to and self.effective_to < today:
            return "expired"
        return "active"

    @classmethod
    def get_active_rate(cls, company, customer_id, product_id, uom_id, on_date):
        """
        Return the active CustomerItemRate for a given combination on a date,
        or None if no matching rate exists.
        Picks the most recent effective_from that is <= on_date.
        """
        return (
            cls.objects.filter(
                company=company,
                customer_id=customer_id,
                product_id=product_id,
                uom_id=uom_id,
                effective_from__lte=on_date,
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on_date))
            .order_by("-effective_from")
            .first()
        )


# ─────────────────────────────────────────────────────────────
# Sales Invoice
# ─────────────────────────────────────────────────────────────
class SalesInvoice(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft",      "Draft"),
        ("confirmed",  "Confirmed"),
        ("posted",     "Posted"),
        ("cancelled",  "Cancelled"),
    )

    invoice_number  = models.CharField(max_length=50, unique=True, editable=False)
    invoice_date    = models.DateField()
    due_date        = models.DateField(null=True, blank=True)

    customer        = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="sales_invoices"
    )
    # Denormalized snapshot at invoice creation time
    customer_name    = models.CharField(max_length=255, blank=True)
    customer_address = models.TextField(blank=True)
    customer_gstin   = models.CharField(max_length=20, blank=True)

    status   = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    remarks  = models.TextField(blank=True)

    # Stored totals (recomputed on every save)
    subtotal        = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_total       = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    charges_total   = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    round_off       = models.DecimalField(max_digits=8,  decimal_places=2, default=0)
    grand_total     = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    posted_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="posted_sales_invoices"
    )
    posted_at  = models.DateTimeField(null=True, blank=True)

    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="cancelled_sales_invoices"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sales_invoices",
    )

    class Meta:
        db_table = "sales_invoices"
        ordering = ["-invoice_date", "-id"]
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "invoice_date"]),
            models.Index(fields=["company", "customer"]),
        ]

    def __str__(self):
        return self.invoice_number

    def save(self, *args, **kwargs):
        if not self.invoice_number:
            from apps.sales.utils.invoice_number import generate_sales_invoice_number
            self.invoice_number = generate_sales_invoice_number(SalesInvoice)

        # Denormalize customer info once on creation
        if not self.customer_name and self.customer_id:
            self.customer_name    = self.customer.name
            self.customer_address = self.customer.full_address()
            addr = self.customer.addresses.filter(address_type="billing", is_default=True).first()
            if addr:
                self.customer_gstin = addr.gst_no or ""

        super().save(*args, **kwargs)

    def recompute_totals(self):
        from decimal import ROUND_HALF_UP
        Q2 = Decimal("0.01")

        # ── Items ────────────────────────────────────────────────
        subtotal  = Decimal("0")
        tax_total = Decimal("0")
        for item in self.items.prefetch_related("taxes").all():
            base = (item.quantity * item.rate * (1 - item.discount_percent / 100)).quantize(Q2, ROUND_HALF_UP)
            item_tax = Decimal("0")
            for tax in item.taxes.all():
                item_tax += base * tax.rate / 100
            item_tax = item_tax.quantize(Q2, ROUND_HALF_UP)
            from apps.sales.models import SalesInvoiceItem as _Item
            _Item.objects.filter(pk=item.pk).update(amount=base, tax_amount=item_tax)
            subtotal  += base
            tax_total += item_tax

        # ── Charges ──────────────────────────────────────────────
        base_for_pct  = subtotal
        charges_total = Decimal("0")
        for charge in self.charges.prefetch_related("taxes").all():
            if charge.calculation_type == "percentage":
                cbase = (base_for_pct * charge.rate / 100).quantize(Q2, ROUND_HALF_UP)
            else:
                cbase = charge.rate.quantize(Q2, ROUND_HALF_UP)
            ctax = Decimal("0")
            if charge.taxable:
                for tax in charge.taxes.all():
                    ctax += cbase * tax.rate / 100
            ctax = ctax.quantize(Q2, ROUND_HALF_UP)
            from apps.sales.models import SalesInvoiceCharge as _Chg
            _Chg.objects.filter(pk=charge.pk).update(
                amount=cbase, tax_amount=ctax, total_amount=(cbase + ctax)
            )
            if charge.charge_type == "addition":
                subtotal      += cbase
                tax_total     += ctax
                charges_total += cbase
            else:
                subtotal      -= cbase
                tax_total     -= ctax
                charges_total -= cbase

        round_off       = Decimal(str(self.round_off or 0)).quantize(Q2, ROUND_HALF_UP)
        discount_amount = Decimal(str(self.discount_amount or 0))
        grand_total = max(subtotal + tax_total - discount_amount + round_off, Decimal("0")).quantize(Q2, ROUND_HALF_UP)
        SalesInvoice.objects.filter(pk=self.pk).update(
            subtotal=subtotal.quantize(Q2, ROUND_HALF_UP),
            tax_total=tax_total.quantize(Q2, ROUND_HALF_UP),
            charges_total=charges_total.quantize(Q2, ROUND_HALF_UP),
            grand_total=grand_total,
        )

    @transaction.atomic
    def confirm(self, user=None):
        from rest_framework.exceptions import ValidationError
        locked = SalesInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise ValidationError("Only draft invoices can be confirmed.")
        if not self.items.exists():
            raise ValidationError("Invoice has no items.")
        SalesInvoice.all_objects.filter(pk=self.pk).update(status="confirmed")

    @transaction.atomic
    def post(self, user=None):
        from rest_framework.exceptions import ValidationError
        from django.utils import timezone as tz
        locked = SalesInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "confirmed":
            raise ValidationError("Only confirmed invoices can be posted.")

        self.recompute_totals()

        # Post to Customer AR ledger
        ledger = CustomerLedger.objects.get(customer=self.customer)
        from apps.customers.models import CustomerLedgerEntry
        CustomerLedgerEntry.objects.create(
            ledger=ledger,
            entry_type="invoice",
            reference_id=self.pk,
            reference_number=self.invoice_number,
            entry_date=self.invoice_date,
            description=f"Sales Invoice {self.invoice_number}",
            credit_amount=self.grand_total,
            debit_amount=Decimal("0"),
        )

        SalesInvoice.all_objects.filter(pk=self.pk).update(
            status="posted",
            posted_by=user,
            posted_at=tz.now(),
        )

    @transaction.atomic
    def cancel(self, user=None):
        from rest_framework.exceptions import ValidationError
        from django.utils import timezone as tz
        locked = SalesInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status == "posted":
            raise ValidationError(
                "Posted invoices cannot be cancelled. Raise a credit note instead."
            )
        if locked.status == "cancelled":
            raise ValidationError("Invoice is already cancelled.")
        SalesInvoice.all_objects.filter(pk=self.pk).update(
            status="cancelled",
            cancelled_by=user,
            cancelled_at=tz.now(),
        )


# ─────────────────────────────────────────────────────────────
# Sales Invoice Item
# ─────────────────────────────────────────────────────────────
class SalesInvoiceItem(models.Model):
    RATE_SOURCE_CHOICES = (
        ("customer_rate",    "Customer Rate Master"),
        ("product_default",  "Product Default Price"),
        ("manual_override",  "Manual Override"),
    )

    sales_invoice   = models.ForeignKey(
        SalesInvoice, on_delete=models.CASCADE, related_name="items"
    )
    product         = models.ForeignKey(Product, on_delete=models.PROTECT)
    uom             = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    quantity        = models.DecimalField(max_digits=15, decimal_places=4)
    rate            = models.DecimalField(max_digits=15, decimal_places=4)
    rate_source     = models.CharField(
        max_length=20, choices=RATE_SOURCE_CHOICES, default="manual_override"
    )
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    amount          = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount      = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    taxes           = models.ManyToManyField(
        "accounting.Tax", blank=True, related_name="sales_invoice_items"
    )
    remarks         = models.CharField(max_length=255, blank=True)
    # Source warehouse/department (copied from CDC item)
    warehouse  = models.ForeignKey(Warehouse, null=True, blank=True, on_delete=models.SET_NULL)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL)
    # Editable post-dispatch fields (Update Invoice flow)
    num_boxes             = models.PositiveIntegerField(default=0)
    customer_product_code = models.CharField(max_length=100, blank=True)
    customer_po_number    = models.CharField(max_length=100, blank=True)

    class Meta:
        db_table = "sales_invoice_items"

    def __str__(self):
        return f"{self.sales_invoice.invoice_number} | {self.product.product_code} × {self.quantity}"

    def save(self, *args, **kwargs):
        qty   = self.quantity or Decimal("0")
        rate  = self.rate or Decimal("0")
        disc  = self.discount_percent or Decimal("0")
        self.amount = (qty * rate * (1 - disc / 100)).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


# ─────────────────────────────────────────────────────────────
# Sales Invoice Charge  (addition / deduction)
# ─────────────────────────────────────────────────────────────
class SalesInvoiceCharge(models.Model):
    CHARGE_TYPE_CHOICES = (("addition", "Addition"), ("deduction", "Deduction"))
    CALC_TYPE_CHOICES   = (("fixed", "Fixed"), ("percentage", "Percentage"))

    sales_invoice    = models.ForeignKey(
        SalesInvoice, on_delete=models.CASCADE, related_name="charges"
    )
    name             = models.CharField(max_length=255)
    charge_type      = models.CharField(max_length=20, choices=CHARGE_TYPE_CHOICES, default="addition")
    calculation_type = models.CharField(max_length=20, choices=CALC_TYPE_CHOICES, default="fixed")
    rate             = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    amount           = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    taxable          = models.BooleanField(default=False)
    taxes            = models.ManyToManyField(
        "accounting.Tax", blank=True, related_name="sales_invoice_charges"
    )
    tax_amount       = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_amount     = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "sales_invoice_charges"

    def __str__(self):
        return f"{self.sales_invoice.invoice_number} | {self.name}"


# ─────────────────────────────────────────────────────────────
# Sales Order  (PO received from customer)
# ─────────────────────────────────────────────────────────────
class SalesOrder(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft",            "Draft"),
        ("pending_approval", "Pending Approval"),
        ("approved",         "Approved"),
        ("processing",       "Processing"),
        ("dispatched",       "Dispatched"),
        ("completed",        "Completed"),
        ("cancelled",        "Cancelled"),
        ("rejected",         "Rejected"),
    )
    PRIORITY_CHOICES = (
        ("low",    "Low"),
        ("normal", "Normal"),
        ("high",   "High"),
        ("urgent", "Urgent"),
    )

    order_number       = models.CharField(max_length=50, unique=True, blank=True, editable=False)
    customer           = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="sales_orders")
    order_date         = models.DateField(auto_now_add=True)
    delivery_date      = models.DateField(null=True, blank=True)
    status             = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    priority           = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default="normal")
    customer_po_ref    = models.CharField(max_length=100, blank=True, help_text="Customer's own PO reference number")
    sales_staff        = models.ForeignKey(
        CustomerContact, on_delete=models.SET_NULL, null=True, blank=True, related_name="sales_orders"
    )
    remarks_customer   = models.TextField(blank=True)
    remarks_sales_team = models.TextField(blank=True)
    total_amount       = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    taxes              = models.ManyToManyField('accounting.Tax', blank=True, related_name='sales_orders')
    tax_total          = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    charges_total      = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    round_off          = models.DecimalField(max_digits=8,  decimal_places=2, default=0)
    grand_total        = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    # Approval
    approved_by      = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="approved_sales_orders"
    )
    approved_at      = models.DateTimeField(null=True, blank=True)
    approval_remarks = models.TextField(blank=True)

    # Rejection
    rejected_by      = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rejected_sales_orders"
    )
    rejected_at      = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    financial_year   = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sales_orders",
    )

    class Meta:
        db_table = "sales_orders"
        ordering = ["-order_date", "-id"]
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "customer"]),
            models.Index(fields=["company", "order_date"]),
        ]

    def __str__(self):
        return self.order_number

    def save(self, *args, **kwargs):
        if not self.order_number:
            from apps.sales.utils.order_number import generate_sales_order_number
            self.order_number = generate_sales_order_number(SalesOrder)
        super().save(*args, **kwargs)

    def recompute_total(self):
        from django.db.models import Sum
        agg = self.items.aggregate(total=Sum("amount"))
        subtotal = (agg["total"] or Decimal("0")).quantize(Decimal("0.01"))

        # Step 1: charges (percentage charges use subtotal as base)
        charges_total = Decimal("0")
        for charge in self.charges.all():
            if charge.calculation_type == "percentage":
                c_amt = (subtotal * charge.rate / 100).quantize(Decimal("0.01"))
            else:
                c_amt = charge.rate.quantize(Decimal("0.01"))
            if charge.charge_type == "deduction":
                c_amt = -c_amt
            SalesOrderCharge.objects.filter(pk=charge.pk).update(amount=abs(c_amt))
            charges_total += c_amt

        # Step 2: tax applied on (subtotal + charges)
        tax_base  = subtotal + charges_total
        tax_total = Decimal("0")
        for tax in self.taxes.all():
            tax_total += (tax_base * tax.rate / 100).quantize(Decimal("0.01"))

        round_off = Decimal(str(self.round_off or 0)).quantize(Decimal("0.01"))
        grand_total = (tax_base + tax_total + round_off).quantize(Decimal("0.01"))

        SalesOrder.objects.filter(pk=self.pk).update(
            total_amount=subtotal,
            tax_total=tax_total,
            charges_total=charges_total,
            grand_total=grand_total,
        )
        self.total_amount = subtotal
        self.tax_total = tax_total
        self.charges_total = charges_total
        self.grand_total = grand_total

    @transaction.atomic
    def submit_for_approval(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise DRFValidationError("Only draft orders can be submitted for approval.")
        if not self.items.exists():
            raise DRFValidationError("Sales order has no items.")
        SalesOrder.all_objects.filter(pk=self.pk).update(status="pending_approval")

    @transaction.atomic
    def approve(self, user=None, remarks=""):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from django.utils import timezone as tz
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "pending_approval":
            raise DRFValidationError("Only orders pending approval can be approved.")
        SalesOrder.all_objects.filter(pk=self.pk).update(
            status="approved",
            approved_by=user,
            approved_at=tz.now(),
            approval_remarks=remarks,
        )

    @transaction.atomic
    def reject(self, user=None, reason=""):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from django.utils import timezone as tz
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "pending_approval":
            raise DRFValidationError("Only orders pending approval can be rejected.")
        SalesOrder.all_objects.filter(pk=self.pk).update(
            status="rejected",
            rejected_by=user,
            rejected_at=tz.now(),
            rejection_reason=reason,
        )

    @transaction.atomic
    def mark_processing(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "approved":
            raise DRFValidationError("Only approved orders can be marked as processing.")
        SalesOrder.all_objects.filter(pk=self.pk).update(status="processing")

    @transaction.atomic
    def mark_dispatched(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "processing":
            raise DRFValidationError("Only processing orders can be marked as dispatched.")
        SalesOrder.all_objects.filter(pk=self.pk).update(status="dispatched")

    @transaction.atomic
    def mark_completed(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "dispatched":
            raise DRFValidationError("Only dispatched orders can be marked as completed.")
        SalesOrder.all_objects.filter(pk=self.pk).update(status="completed")

    @transaction.atomic
    def cancel(self, user=None):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = SalesOrder.all_objects.select_for_update().get(pk=self.pk)
        if locked.status in ("completed", "cancelled"):
            raise DRFValidationError(f"Cannot cancel a {locked.status} order.")
        from apps.sales.services.procurement import release_reservations
        release_reservations(self, user)
        SalesOrder.all_objects.filter(pk=self.pk).update(status="cancelled")


# ─────────────────────────────────────────────────────────────
# Sales Order Item
# ─────────────────────────────────────────────────────────────
class SalesOrderItem(models.Model):
    RATE_SOURCE_CHOICES = (
        ("customer_rate",   "Customer Rate Master"),
        ("manual_override", "Manual Override"),
    )

    sales_order  = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name="items")
    item         = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_order_items")
    item_variant = models.ForeignKey(
        "bom.ItemVariant", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sales_order_items"
    )
    quantity     = models.DecimalField(max_digits=15, decimal_places=4)
    uom          = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="sales_order_items")
    rate         = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    rate_source  = models.CharField(max_length=20, choices=RATE_SOURCE_CHOICES, default="manual_override")
    amount       = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    remarks      = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "sales_order_items"

    def __str__(self):
        return f"{self.sales_order.order_number} | {self.item.product_code} × {self.quantity}"

    def save(self, *args, **kwargs):
        qty  = self.quantity or Decimal("0")
        rate = self.rate or Decimal("0")
        self.amount = (qty * rate).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


# ─────────────────────────────────────────────────────────────
# Sales Order Charge
# ─────────────────────────────────────────────────────────────
class SalesOrderCharge(models.Model):
    CHARGE_TYPE_CHOICES = (("addition", "Addition"), ("deduction", "Deduction"))
    CALC_TYPE_CHOICES   = (("fixed", "Fixed"), ("percentage", "Percentage"))

    sales_order      = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name="charges")
    name             = models.CharField(max_length=255)
    charge_type      = models.CharField(max_length=20, choices=CHARGE_TYPE_CHOICES, default="addition")
    calculation_type = models.CharField(max_length=20, choices=CALC_TYPE_CHOICES, default="fixed")
    rate             = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    amount           = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "sales_order_charges"
        ordering = ["id"]

    def __str__(self):
        return f"{self.sales_order.order_number} | {self.name}"


# ─────────────────────────────────────────────────────────────
# Proforma Invoice
# ─────────────────────────────────────────────────────────────
class ProformaInvoice(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft",     "Draft"),
        ("sent",      "Sent"),
        ("cancelled", "Cancelled"),
    )
    CUSTOMER_APPROVAL_CHOICES = (
        ("pending",  "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    )

    pi_number    = models.CharField(max_length=50, unique=True, blank=True, editable=False)
    sales_order  = models.ForeignKey(
        "sales.SalesOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="proforma_invoices",
    )
    customer     = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="proforma_invoices"
    )
    pi_date      = models.DateField()
    valid_until  = models.DateField(null=True, blank=True)
    status       = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")

    customer_approval_status = models.CharField(
        max_length=20, choices=CUSTOMER_APPROVAL_CHOICES, default="pending"
    )
    customer_approval_notes = models.TextField(blank=True)
    customer_approved_at    = models.DateTimeField(null=True, blank=True)

    taxes         = models.ManyToManyField("accounting.Tax", blank=True, related_name="proforma_invoices")
    total_amount  = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_total     = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    charges_total = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    round_off     = models.DecimalField(max_digits=8,  decimal_places=2, default=0)
    grand_total   = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    remarks_customer = models.TextField(blank=True)
    remarks_internal = models.TextField(blank=True)

    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="proforma_invoices",
    )

    class Meta:
        db_table = "proforma_invoices"
        ordering = ["-pi_date", "-id"]
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "customer"]),
            models.Index(fields=["company", "pi_date"]),
        ]

    def __str__(self):
        return self.pi_number or f"PI-{self.pk}"

    def save(self, *args, **kwargs):
        if not self.pi_number:
            from apps.sales.utils.pi_number import generate_pi_number
            self.pi_number = generate_pi_number(ProformaInvoice)
        super().save(*args, **kwargs)

    def recompute_total(self):
        from django.db.models import Sum
        agg = self.items.aggregate(total=Sum("amount"))
        subtotal = (agg["total"] or Decimal("0")).quantize(Decimal("0.01"))

        # Step 1: charges (percentage charges use subtotal as base)
        charges_total = Decimal("0")
        for charge in self.charges.all():
            if charge.calculation_type == "percentage":
                c_amt = (subtotal * charge.rate / 100).quantize(Decimal("0.01"))
            else:
                c_amt = charge.rate.quantize(Decimal("0.01"))
            if charge.charge_type == "deduction":
                c_amt = -c_amt
            ProformaInvoiceCharge.objects.filter(pk=charge.pk).update(amount=abs(c_amt))
            charges_total += c_amt

        # Step 2: tax applied on (subtotal + charges)
        tax_base  = subtotal + charges_total
        tax_total = Decimal("0")
        for tax in self.taxes.all():
            tax_total += (tax_base * tax.rate / 100).quantize(Decimal("0.01"))

        round_off = Decimal(str(self.round_off or 0)).quantize(Decimal("0.01"))
        grand_total = (tax_base + tax_total + round_off).quantize(Decimal("0.01"))

        ProformaInvoice.objects.filter(pk=self.pk).update(
            total_amount=subtotal,
            tax_total=tax_total,
            charges_total=charges_total,
            grand_total=grand_total,
        )
        self.total_amount = subtotal
        self.tax_total = tax_total
        self.charges_total = charges_total
        self.grand_total = grand_total

    @transaction.atomic
    def mark_sent(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = ProformaInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise DRFValidationError("Only draft proforma invoices can be marked as sent.")
        ProformaInvoice.all_objects.filter(pk=self.pk).update(
            status="sent", customer_approval_status="pending"
        )

    @transaction.atomic
    def mark_customer_approved(self, notes=""):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from django.utils import timezone as tz
        locked = ProformaInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "sent":
            raise DRFValidationError("Only sent proforma invoices can be marked as customer-approved.")
        ProformaInvoice.all_objects.filter(pk=self.pk).update(
            customer_approval_status="approved",
            customer_approved_at=tz.now(),
            customer_approval_notes=notes,
        )

    @transaction.atomic
    def mark_customer_rejected(self, notes=""):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = ProformaInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "sent":
            raise DRFValidationError("Only sent proforma invoices can be marked as customer-rejected.")
        ProformaInvoice.all_objects.filter(pk=self.pk).update(
            customer_approval_status="rejected",
            customer_approval_notes=notes,
        )

    @transaction.atomic
    def cancel(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        locked = ProformaInvoice.all_objects.select_for_update().get(pk=self.pk)
        if locked.status == "cancelled":
            raise DRFValidationError("Proforma invoice is already cancelled.")
        ProformaInvoice.all_objects.filter(pk=self.pk).update(status="cancelled")


# ─────────────────────────────────────────────────────────────
# Proforma Invoice Item
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceItem(models.Model):
    proforma_invoice = models.ForeignKey(
        ProformaInvoice, on_delete=models.CASCADE, related_name="items"
    )
    item         = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="pi_items")
    item_variant = models.ForeignKey(
        "bom.ItemVariant", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="pi_items"
    )
    quantity = models.DecimalField(max_digits=15, decimal_places=4)
    uom      = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="pi_items")
    rate     = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    amount   = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    remarks  = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "proforma_invoice_items"

    def __str__(self):
        return f"{self.proforma_invoice.pi_number} | {self.item.product_code} × {self.quantity}"

    def save(self, *args, **kwargs):
        qty  = self.quantity or Decimal("0")
        rate = self.rate or Decimal("0")
        self.amount = (qty * rate).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


# ─────────────────────────────────────────────────────────────
# Proforma Invoice Charge
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceCharge(models.Model):
    CHARGE_TYPE_CHOICES = (("addition", "Addition"), ("deduction", "Deduction"))
    CALC_TYPE_CHOICES   = (("fixed", "Fixed"), ("percentage", "Percentage"))

    proforma_invoice = models.ForeignKey(
        ProformaInvoice, on_delete=models.CASCADE, related_name="charges"
    )
    name             = models.CharField(max_length=255)
    charge_type      = models.CharField(max_length=20, choices=CHARGE_TYPE_CHOICES, default="addition")
    calculation_type = models.CharField(max_length=20, choices=CALC_TYPE_CHOICES, default="fixed")
    rate             = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    amount           = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "proforma_invoice_charges"
        ordering = ["id"]

    def __str__(self):
        return f"{self.proforma_invoice.pi_number} | {self.name}"
