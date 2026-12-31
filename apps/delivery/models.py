from django.db import models, transaction
from django.conf import settings
from django.db.models import F, Q
from rest_framework.exceptions import ValidationError

from apps.core.models import BaseModel, CompanyAwareModel
from apps.product.models import Product, UnitOfMeasure, ProductCategory
from apps.inventory.models import Warehouse, Department, Stock, StockLedgerEntry


# ──────────────────────────────────────────────
# Packing Box
# ──────────────────────────────────────────────
class PackingBox(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = [
        ("open",             "Open"),
        ("packed",           "Packed"),
        ("partial_dispatch", "Partial Dispatch"),
        ("dispatched",       "Dispatched"),
        ("delivered",        "Delivered"),
    ]

    box_number = models.CharField(max_length=100, unique=True, editable=False)
    barcode    = models.CharField(max_length=200, blank=True)
    category   = models.ForeignKey(
        ProductCategory, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="packing_boxes"
    )
    warehouse  = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="packing_boxes")
    department = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="packing_boxes"
    )
    status     = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    remarks    = models.TextField(blank=True)
    packed_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="packed_boxes"
    )
    packed_at  = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "packing_boxes"
        indexes  = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "warehouse"]),
            models.Index(fields=["barcode"]),
        ]

    def save(self, *args, **kwargs):
        if not self.box_number:
            self.box_number = self._generate_number()
        if not self.barcode:
            self.barcode = self.box_number
        super().save(*args, **kwargs)

    def _generate_number(self):
        from apps.product.models import ProductCategory
        prefix = "BOX"
        if self.category_id:
            cat = ProductCategory.all_objects.filter(pk=self.category_id).first()
            if cat:
                raw = (cat.prefix or "").strip()
                if not raw:
                    # Auto-derive: first 3 alpha characters of category name
                    raw = "".join(c for c in cat.name if c.isalpha())[:3]
                if raw:
                    prefix = raw.upper()
        seq = PackingBox.all_objects.filter(
            box_number__startswith=prefix
        ).count() + 1
        return f"{prefix}{seq:04d}"

    def __str__(self):
        return self.box_number


# ──────────────────────────────────────────────
# Packing Box Items
# ──────────────────────────────────────────────
class PackingBoxItem(models.Model):
    packing_box = models.ForeignKey(PackingBox, on_delete=models.CASCADE, related_name="items")
    product     = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity    = models.DecimalField(max_digits=15, decimal_places=4)
    uom         = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    remarks     = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table        = "packing_box_items"
        unique_together = [("packing_box", "product", "uom")]

    def __str__(self):
        return f"{self.packing_box.box_number} | {self.product} × {self.quantity}"


# ──────────────────────────────────────────────
# Customer Delivery Challan
# ──────────────────────────────────────────────
class CustomerDeliveryChallan(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = [
        ("draft",      "Draft"),
        ("confirmed",  "Confirmed"),
        ("dispatched", "Dispatched"),
        ("delivered",  "Delivered"),
        ("cancelled",  "Cancelled"),
    ]

    dc_number    = models.CharField(max_length=100, unique=True, editable=False)
    dc_date      = models.DateField()
    warehouse    = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="customer_challans")
    department   = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="customer_challans"
    )
    customer     = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="delivery_challans"
    )
    delivery_address = models.ForeignKey(
        "customers.CustomerAddress", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="delivery_challans"
    )
    # Denormalized snapshot
    customer_name         = models.CharField(max_length=255, blank=True)
    delivery_address_text = models.TextField(blank=True)

    DISPATCH_TYPE_CHOICES = [
        ("own",     "Own"),
        ("outside", "Outside"),
    ]

    status         = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    dispatch_type  = models.CharField(max_length=20, choices=DISPATCH_TYPE_CHOICES, default="own")
    transport_name = models.CharField(max_length=100, blank=True)
    lr_number      = models.CharField(max_length=50, blank=True)
    driver_name    = models.CharField(max_length=100, blank=True)
    mbl_number     = models.CharField(max_length=50, blank=True)
    remarks        = models.TextField(blank=True)

    sales_invoice = models.ForeignKey(
        "sales.SalesInvoice", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="source_challans"
    )

    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="dispatched_challans"
    )
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at  = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="customer_delivery_challans",
    )

    class Meta:
        db_table = "customer_delivery_challans"
        indexes  = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "dc_date"]),
            models.Index(fields=["company", "customer"]),
        ]

    def save(self, *args, **kwargs):
        if not self.dc_number:
            from apps.delivery.utils.challan_number import generate_cdc_number
            self.dc_number = generate_cdc_number(CustomerDeliveryChallan)
        if self.customer_id and not self.customer_name:
            self.customer_name = self.customer.name
        if self.delivery_address_id and not self.delivery_address_text:
            addr = self.delivery_address
            parts = [
                addr.address_line1, addr.address_line2,
                addr.city, addr.state, addr.postal_code, addr.country,
            ]
            self.delivery_address_text = ", ".join(p for p in parts if p)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.dc_number

    INVOICE_STATUS_CHOICES = [
        ("invoice_generated", "Invoice Generated"),
        ("pending_invoice",   "Pending Invoice"),
        ("not_applicable",    "Not Applicable"),
    ]

    @property
    def invoice_status(self):
        if self.sales_invoice_id:
            return "invoice_generated"
        if self.status in ("dispatched", "delivered"):
            return "pending_invoice"
        return "not_applicable"

    @transaction.atomic
    def dispatch(self, user=None):
        from django.utils import timezone as tz
        locked = CustomerDeliveryChallan.all_objects.select_for_update().get(pk=self.pk)
        if locked.status not in ("draft", "confirmed"):
            raise ValidationError("Only draft or confirmed challans can be dispatched.")

        items = list(self.items.select_related("product", "uom", "packing_box").all())
        if not items:
            raise ValidationError("Challan has no items.")

        for item in items:
            # Validate dc_quantity ≤ packed_quantity
            if item.dc_quantity > item.packed_quantity:
                raise ValidationError(
                    f"DC quantity {item.dc_quantity} exceeds packed quantity "
                    f"{item.packed_quantity} for {item.product}."
                )
            # Deduct warehouse stock
            try:
                wh_stock = Stock.objects.select_for_update().get(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    product=item.product,
                    uom=item.uom,
                )
            except Stock.DoesNotExist:
                raise ValidationError(
                    f"No stock found for {item.product} in warehouse."
                )
            if wh_stock.quantity < item.dc_quantity:
                raise ValidationError(
                    f"Insufficient stock for {item.product}: "
                    f"available {wh_stock.quantity}, requested {item.dc_quantity}."
                )
            Stock.objects.filter(pk=wh_stock.pk).update(
                quantity=F("quantity") - item.dc_quantity
            )
            # Also deduct department-level stock when a department is specified
            if locked.department_id:
                from apps.inventory.models import DepartmentStock
                dept_stock = DepartmentStock.objects.filter(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    department=locked.department,
                    product=item.product,
                    uom=item.uom,
                ).select_for_update().first()
                if dept_stock:
                    DepartmentStock.objects.filter(pk=dept_stock.pk).update(
                        quantity=F("quantity") - item.dc_quantity
                    )
            StockLedgerEntry.objects.create(
                company=locked.company,
                product=item.product,
                warehouse=locked.warehouse,
                department=locked.department,
                transaction_type="TRANSFER_OUT",
                quantity_in=0,
                quantity_out=item.dc_quantity,
                uom=item.uom,
                reference=f"CDC {locked.dc_number}",
                transaction_date=locked.dc_date,
                created_by=user,
            )

        # Mark linked boxes as partial_dispatch or dispatched based on actual quantities
        from django.db.models import Sum as _Sum
        current_by_box = {}
        for item in items:
            if item.packing_box_id:
                current_by_box[item.packing_box_id] = (
                    current_by_box.get(item.packing_box_id, 0) + float(item.dc_quantity)
                )
        if current_by_box:
            box_ids = list(current_by_box.keys())
            packed_totals = {
                r["packing_box_id"]: float(r["total"])
                for r in PackingBoxItem.objects.filter(
                    packing_box_id__in=box_ids
                ).values("packing_box_id").annotate(total=_Sum("quantity"))
            }
            prev_dispatched = {
                r["packing_box_id"]: float(r["total"])
                for r in CustomerDCItem.objects.filter(
                    packing_box_id__in=box_ids,
                    challan__status__in=["dispatched", "delivered"],
                ).values("packing_box_id").annotate(total=_Sum("dc_quantity"))
            }
            for box_id in box_ids:
                total_packed = packed_totals.get(box_id, 0)
                total_dispatched = prev_dispatched.get(box_id, 0) + current_by_box.get(box_id, 0)
                if total_packed > 0 and total_dispatched >= total_packed:
                    new_status = "dispatched"
                elif total_dispatched > 0:
                    new_status = "partial_dispatch"
                else:
                    new_status = "packed"
                PackingBox.objects.filter(pk=box_id).update(status=new_status)

        CustomerDeliveryChallan.all_objects.filter(pk=self.pk).update(
            status="dispatched",
            dispatched_by=user,
            dispatched_at=tz.now(),
        )

    @transaction.atomic
    def convert_to_invoice(self, user=None):
        from django.utils import timezone as tz
        from apps.sales.models import SalesInvoice, SalesInvoiceItem, CustomerItemRate
        from apps.product.models import Product as ProductModel

        if self.sales_invoice_id:
            raise ValidationError("This challan has already been converted to an invoice.")
        if self.status not in ("dispatched", "delivered"):
            raise ValidationError("Only dispatched or delivered challans can be converted to invoice.")

        invoice = SalesInvoice.objects.create(
            company=self.company,
            invoice_date=tz.now().date(),
            customer=self.customer,
            discount_amount=0,
            remarks=f"From DC {self.dc_number}",
        )

        for item in self.items.select_related("product", "uom").all():
            rate_obj = CustomerItemRate.get_active_rate(
                company=self.company,
                customer_id=self.customer_id,
                product_id=item.product_id,
                uom_id=item.uom_id,
                on_date=tz.now().date(),
            )
            if rate_obj:
                rate = rate_obj.rate
                rate_source = "customer_rate"
            else:
                try:
                    prod = ProductModel.objects.get(pk=item.product_id, company=self.company)
                    rate = prod.selling_price
                except ProductModel.DoesNotExist:
                    rate = 0
                rate_source = "product_default"

            SalesInvoiceItem.objects.create(
                sales_invoice=invoice,
                product=item.product,
                uom=item.uom,
                quantity=item.dc_quantity,
                rate=rate,
                rate_source=rate_source,
                discount_percent=0,
                tax_amount=0,
                remarks=item.remarks,
                warehouse=self.warehouse,
                department=self.department,
                num_boxes=item.num_boxes,
                customer_product_code=item.customer_product_code,
                customer_po_number=item.customer_po_number,
            )

        invoice.recompute_totals()
        CustomerDeliveryChallan.all_objects.filter(pk=self.pk).update(sales_invoice=invoice)
        self.sales_invoice = invoice
        return invoice


# ──────────────────────────────────────────────
# Customer DC Item
# ──────────────────────────────────────────────
class CustomerDCItem(models.Model):
    challan         = models.ForeignKey(CustomerDeliveryChallan, on_delete=models.CASCADE, related_name="items")
    packing_box     = models.ForeignKey(
        PackingBox, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="dc_items"
    )
    product         = models.ForeignKey(Product, on_delete=models.PROTECT)
    uom             = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    packed_quantity = models.DecimalField(max_digits=15, decimal_places=4)
    dc_quantity     = models.DecimalField(max_digits=15, decimal_places=4)
    remarks         = models.CharField(max_length=255, blank=True)
    # Update-invoice fields (editable after DC is dispatched)
    num_boxes             = models.PositiveIntegerField(default=0)
    customer_product_code = models.CharField(max_length=100, blank=True)
    customer_po_number    = models.CharField(max_length=100, blank=True)

    class Meta:
        db_table = "customer_dc_items"

    def __str__(self):
        return f"{self.challan.dc_number} | {self.product} × {self.dc_quantity}"


# ──────────────────────────────────────────────
# Job Work Challan
# ──────────────────────────────────────────────
class JobWorkChallan(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = [
        ("draft",              "Draft"),
        ("sent",               "Sent"),
        ("partially_received", "Partially Received"),
        ("received",           "Fully Received"),
        ("cancelled",          "Cancelled"),
    ]

    dc_number    = models.CharField(max_length=100, unique=True, editable=False)
    dc_date      = models.DateField()
    warehouse    = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="job_work_challans")
    department   = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="job_work_challans"
    )
    supplier     = models.ForeignKey(
        "suppliers.Supplier", on_delete=models.PROTECT, related_name="job_work_challans"
    )

    status         = models.CharField(max_length=25, choices=STATUS_CHOICES, default="draft")
    transport_name = models.CharField(max_length=100, blank=True)
    lr_number      = models.CharField(max_length=50, blank=True)
    driver_name    = models.CharField(max_length=100, blank=True)
    mbl_number     = models.CharField(max_length=50, blank=True)
    remarks        = models.TextField(blank=True)

    sent_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sent_job_work_challans"
    )
    sent_at  = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="job_work_challans",
    )
    job_work_order = models.ForeignKey(
        "jobwork.JobWorkOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="delivery_challans",
    )
    job_work_assignment = models.ForeignKey(
        "jobwork.JobWorkAssignment", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="delivery_challans",
    )

    class Meta:
        db_table = "job_work_challans"
        indexes  = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "dc_date"]),
            models.Index(fields=["company", "supplier"]),
            models.Index(fields=["company", "job_work_order"]),
        ]

    def save(self, *args, **kwargs):
        if not self.dc_number:
            from apps.delivery.utils.challan_number import generate_jwc_number
            self.dc_number = generate_jwc_number(JobWorkChallan)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.dc_number

    @transaction.atomic
    def send(self, user=None):
        from django.utils import timezone as tz
        locked = JobWorkChallan.all_objects.select_for_update().get(pk=self.pk)
        if locked.status != "draft":
            raise ValidationError("Only draft challans can be sent.")

        items = list(self.items.select_related("product", "uom").all())
        if not items:
            raise ValidationError("Challan has no items.")

        for item in items:
            try:
                wh_stock = Stock.objects.select_for_update().get(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    product=item.product,
                    uom=item.uom,
                )
            except Stock.DoesNotExist:
                raise ValidationError(
                    f"No stock found for {item.product} in warehouse."
                )
            if wh_stock.quantity < item.quantity_sent:
                raise ValidationError(
                    f"Insufficient stock for {item.product}: "
                    f"available {wh_stock.quantity}, requested {item.quantity_sent}."
                )
            Stock.objects.filter(pk=wh_stock.pk).update(
                quantity=F("quantity") - item.quantity_sent
            )
            StockLedgerEntry.objects.create(
                company=locked.company,
                product=item.product,
                warehouse=locked.warehouse,
                department=locked.department,
                transaction_type="TRANSFER_OUT",
                quantity_in=0,
                quantity_out=item.quantity_sent,
                uom=item.uom,
                reference=f"JWC {locked.dc_number}",
                transaction_date=locked.dc_date,
                created_by=user,
            )

        JobWorkChallan.all_objects.filter(pk=self.pk).update(
            status="sent",
            sent_by=user,
            sent_at=tz.now(),
        )

    def update_receipt_status(self):
        items = list(self.items.all())
        if not items:
            return
        all_received = all(item.quantity_received >= item.quantity_sent for item in items)
        any_received = any(item.quantity_received > 0 for item in items)
        if all_received:
            JobWorkChallan.all_objects.filter(pk=self.pk).update(status="received")
        elif any_received:
            JobWorkChallan.all_objects.filter(pk=self.pk).update(status="partially_received")


# ──────────────────────────────────────────────
# Job Work Item
# ──────────────────────────────────────────────
class JobWorkItem(models.Model):
    challan           = models.ForeignKey(JobWorkChallan, on_delete=models.CASCADE, related_name="items")
    product           = models.ForeignKey(Product, on_delete=models.PROTECT)
    uom               = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    quantity_sent     = models.DecimalField(max_digits=15, decimal_places=4)
    quantity_received = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    remarks           = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "job_work_items"

    def __str__(self):
        return f"{self.challan.dc_number} | {self.product} × {self.quantity_sent}"

    @property
    def pending_quantity(self):
        return self.quantity_sent - self.quantity_received


# ──────────────────────────────────────────────
# Job Work Receipt
# ──────────────────────────────────────────────
class JobWorkReceipt(CompanyAwareModel, BaseModel):
    challan        = models.ForeignKey(JobWorkChallan, on_delete=models.PROTECT, related_name="receipts")
    receipt_number = models.CharField(max_length=100, unique=True, editable=False)
    receipt_date   = models.DateField()
    remarks        = models.TextField(blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="job_work_receipts",
    )

    class Meta:
        db_table = "job_work_receipts"
        ordering = ["-receipt_date", "-id"]

    def save(self, *args, **kwargs):
        if not self.receipt_number:
            from apps.delivery.utils.challan_number import generate_jwr_number
            self.receipt_number = generate_jwr_number(JobWorkReceipt)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.receipt_number


# ──────────────────────────────────────────────
# Job Work Receipt Item
# ──────────────────────────────────────────────
class JobWorkReceiptItem(models.Model):
    receipt           = models.ForeignKey(JobWorkReceipt, on_delete=models.CASCADE, related_name="items")
    job_work_item     = models.ForeignKey(JobWorkItem, on_delete=models.PROTECT, related_name="receipt_items")
    quantity_received = models.DecimalField(max_digits=15, decimal_places=4)
    remarks           = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "job_work_receipt_items"

    def __str__(self):
        return f"{self.receipt.receipt_number} | {self.job_work_item.product} × {self.quantity_received}"

