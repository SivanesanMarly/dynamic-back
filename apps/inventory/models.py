# inventory/models.py
from django.db import models, transaction
from django.conf import settings
from django.db.models import F, Sum
from rest_framework.exceptions import ValidationError

from django.conf import settings

from apps.core.models import BaseModel, CompanyAwareModel
from apps.product.models import Product, UnitOfMeasure, ProductBatch
from apps.suppliers.models import Supplier


# ──────────────────────────────────────────────
# Warehouse
# ──────────────────────────────────────────────
class Warehouse(CompanyAwareModel, BaseModel):
    TYPE_INTERNAL = "internal"
    TYPE_EXTERNAL = "external"
    TYPE_BOTH = "both"
    WAREHOUSE_TYPE_CHOICES = [
        (TYPE_INTERNAL, "Internal Warehouse"),
        (TYPE_EXTERNAL, "External Warehouse"),
        (TYPE_BOTH, "General (Internal & External)"),
    ]

    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50)
    location = models.CharField(max_length=255, blank=True)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    contact_person = models.CharField(max_length=150, blank=True)
    warehouse_type = models.CharField(
        max_length=12,
        choices=WAREHOUSE_TYPE_CHOICES,
        default=TYPE_BOTH,
        db_index=True,
        help_text="Internal = in-house factory store; External = outward job work/vendor hub; Both = general store.",
    )

    class Meta:
        db_table = "warehouses"
        unique_together = [("company", "name"), ("company", "code")]
        indexes = [
            models.Index(fields=["company", "is_deleted"]),
            models.Index(fields=["company", "warehouse_type"]),
        ]

    def __str__(self):
        return f"{self.code} – {self.name}"


# ──────────────────────────────────────────────
# Department  (always scoped to a Warehouse)
# ──────────────────────────────────────────────
class Department(CompanyAwareModel, BaseModel):
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="departments",
        null=True,          # nullable for backward-compat; set NOT NULL after migration
        blank=True,
    )
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50)

    class Meta:
        db_table = "departments"
        unique_together = [("company", "warehouse", "code"), ("company", "warehouse", "name")]
        indexes = [models.Index(fields=["company", "warehouse"])]

    def __str__(self):
        return f"{self.code} – {self.name}"


# ──────────────────────────────────────────────
# Employee ↔ Department access mapping
# Supports: one employee → many departments
# ──────────────────────────────────────────────
class EmployeeDepartmentAccess(CompanyAwareModel, models.Model):
    """
    Grants a user access to one or more departments.
    Controls view / create / edit / report permissions at department level.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="dept_access",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="user_access",
    )
    can_view   = models.BooleanField(default=True)
    can_create = models.BooleanField(default=False)
    can_edit   = models.BooleanField(default=False)
    can_report = models.BooleanField(default=False)
    granted_at = models.DateTimeField(auto_now_add=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="dept_access_granted",
    )

    class Meta:
        db_table = "employee_department_access"
        unique_together = [("user", "department")]
        indexes = [models.Index(fields=["user", "company"])]

    def __str__(self):
        return f"{self.user} → {self.department}"


# ──────────────────────────────────────────────
# Department Stock  (per warehouse + department)
# ──────────────────────────────────────────────
class DepartmentStock(CompanyAwareModel, models.Model):
    warehouse  = models.ForeignKey(Warehouse, on_delete=models.PROTECT, null=True, blank=True)
    department = models.ForeignKey(Department, on_delete=models.CASCADE)
    product    = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity   = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    uom        = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)

    class Meta:
        db_table = "department_stock"
        unique_together = [("company", "warehouse", "department", "product", "uom")]

    def __str__(self):
        return f"{self.department} | {self.product} | {self.quantity} {self.uom}"


# ──────────────────────────────────────────────
# Warehouse Stock
# ──────────────────────────────────────────────
class Stock(CompanyAwareModel, models.Model):
    product   = models.ForeignKey(Product, on_delete=models.PROTECT)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT)
    quantity  = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    uom       = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)

    class Meta:
        db_table = "stock"
        unique_together = [("product", "warehouse", "uom")]
        indexes = [models.Index(fields=["warehouse", "product"])]

    def __str__(self):
        return f"{self.product.name} – {self.quantity} {self.uom.code}"


# ──────────────────────────────────────────────
# GRN Entry  (department-level inward record)
# ──────────────────────────────────────────────
class GRNEntry(CompanyAwareModel, BaseModel):
    """
    Tracks every GRN line at department level with pricing and weight.
    Created when a GoodsReceiptNote is confirmed (via signal/service).
    """
    grn_number  = models.CharField(max_length=50)          # mirrors GoodsReceiptNote.grn_number
    warehouse   = models.ForeignKey(Warehouse, on_delete=models.PROTECT)
    department  = models.ForeignKey(Department, on_delete=models.PROTECT, null=True, blank=True)
    supplier    = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    product     = models.ForeignKey(Product, on_delete=models.PROTECT)
    batch       = models.ForeignKey(
        ProductBatch, null=True, blank=True, on_delete=models.SET_NULL
    )
    batch_lot   = models.CharField(max_length=100, blank=True)
    qty         = models.DecimalField(max_digits=15, decimal_places=4)
    net_weight  = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    uom         = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    grn_price   = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    total_value = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    entry_date     = models.DateField()
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="grn_entries",
    )

    class Meta:
        db_table = "grn_entries"
        indexes = [
            models.Index(fields=["company", "warehouse", "department"]),
            models.Index(fields=["company", "entry_date"]),
            models.Index(fields=["grn_number"]),
        ]

    def save(self, *args, **kwargs):
        if self.qty and self.grn_price:
            self.total_value = self.qty * self.grn_price
        super().save(*args, **kwargs)

    def __str__(self):
        return f"GRN {self.grn_number} | {self.product} | {self.qty}"


# ──────────────────────────────────────────────
# Stock Transfer  (warehouse-mediated ONLY)
# VALID paths:   Dept → Warehouse   OR   Warehouse → Dept
# INVALID path:  Dept → Dept  (enforced by clean())
# ──────────────────────────────────────────────
class StockTransfer(CompanyAwareModel, BaseModel):
    TRANSFER_TYPES = [
        ("DEPT_TO_WH",   "Department to Warehouse"),
        ("WH_TO_DEPT",   "Warehouse to Department"),
        ("WH_TO_WH",     "Warehouse to Warehouse"),
        ("DEPT_TO_DEPT", "Department to Department"),
    ]
    STATUS_CHOICES = [
        ("pending",   "Pending"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ]

    DELIVERY_MODES = [
        ("loose", "Loose Stock"),
        ("box",   "Box-wise"),
    ]

    transfer_number  = models.CharField(max_length=50, unique=True, editable=False)
    transfer_type    = models.CharField(max_length=20, choices=TRANSFER_TYPES)
    delivery_mode    = models.CharField(max_length=10, choices=DELIVERY_MODES, default="loose")
    warehouse        = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="transfers")
    to_warehouse     = models.ForeignKey(
        Warehouse, null=True, blank=True,
        on_delete=models.PROTECT, related_name="transfers_in"
    )
    from_department  = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.PROTECT, related_name="transfers_out"
    )
    to_department    = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.PROTECT, related_name="transfers_in"
    )
    transfer_date    = models.DateField()
    remarks          = models.TextField(blank=True)
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    financial_year   = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="stock_transfers",
    )

    class Meta:
        db_table = "stock_transfers"
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "transfer_date"]),
        ]

    def save(self, *args, **kwargs):
        if not self.transfer_number:
            self.transfer_number = self._generate_number()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_number():
        from django.utils.timezone import now
        import random
        prefix = now().strftime("TRF%Y%m%d")
        suffix = f"{random.randint(1000, 9999)}"
        qs = StockTransfer.all_objects.filter(transfer_number__startswith=prefix)
        seq = qs.count() + 1
        return f"{prefix}{seq:04d}"

    def clean(self):
        """Enforce transfer rules."""
        if self.transfer_type == "DEPT_TO_DEPT":
            if not self.from_department:
                raise ValidationError("DEPT_TO_DEPT requires from_department.")
            if not self.to_department:
                raise ValidationError("DEPT_TO_DEPT requires to_department.")
            if self.from_department_id == self.to_department_id:
                raise ValidationError("Source and destination department must be different.")
        else:
            if self.from_department and self.to_department:
                raise ValidationError(
                    "Direct department-to-department transfer is not allowed. "
                    "Use Dept→Warehouse then Warehouse→Dept."
                )
            if self.transfer_type == "DEPT_TO_WH" and not self.from_department:
                raise ValidationError("DEPT_TO_WH transfer requires from_department.")
            if self.transfer_type == "WH_TO_DEPT" and not self.to_department:
                raise ValidationError("WH_TO_DEPT transfer requires to_department.")
            if self.transfer_type == "WH_TO_WH":
                if not self.to_warehouse:
                    raise ValidationError("WH_TO_WH transfer requires to_warehouse.")
                if self.to_warehouse_id == self.warehouse_id:
                    raise ValidationError("Source and destination warehouse must be different.")

    def __str__(self):
        return self.transfer_number

    @transaction.atomic
    def execute(self, user=None):
        """
        Move stock atomically.
        DEPT_TO_WH: reduces DepartmentStock, increases Stock (warehouse)
        WH_TO_DEPT: reduces Stock (warehouse), increases DepartmentStock
        """
        locked = StockTransfer.all_objects.select_for_update().get(pk=self.pk)
        if locked.status == "completed":
            return
        if locked.status == "cancelled":
            raise ValidationError("Cancelled transfer cannot be executed.")

        items = list(self.items.select_related("product", "uom").all())
        if not items:
            raise ValidationError("Transfer has no items.")

        for item in items:
            if locked.transfer_type == "DEPT_TO_WH":
                # Reduce dept stock
                try:
                    ds = DepartmentStock.objects.select_for_update().get(
                        company=locked.company,
                        warehouse=locked.warehouse,
                        department=locked.from_department,
                        product=item.product,
                        uom=item.uom,
                    )
                except DepartmentStock.DoesNotExist:
                    raise ValidationError(
                        f"No department stock found for {item.product} in "
                        f"{locked.from_department}: available 0, requested {item.quantity}"
                    )
                if ds.quantity < item.quantity:
                    raise ValidationError(
                        f"Insufficient dept stock for {item.product}: "
                        f"available {ds.quantity}, requested {item.quantity}"
                    )
                ds.quantity = F("quantity") - item.quantity
                ds.save(update_fields=["quantity"])

                # Increase warehouse stock
                wh_stock, _ = Stock.objects.get_or_create(
                    company=locked.company, warehouse=locked.warehouse,
                    product=item.product, uom=item.uom,
                    defaults={"quantity": 0},
                )
                Stock.objects.filter(pk=wh_stock.pk).update(
                    quantity=F("quantity") + item.quantity
                )

            elif locked.transfer_type == "WH_TO_DEPT":
                # Reduce warehouse stock
                try:
                    wh_stock = Stock.objects.select_for_update().get(
                        company=locked.company, warehouse=locked.warehouse,
                        product=item.product, uom=item.uom,
                    )
                except Stock.DoesNotExist:
                    raise ValidationError(
                        f"No warehouse stock found for {item.product} in "
                        f"{locked.warehouse}: available 0, requested {item.quantity}"
                    )
                if wh_stock.quantity < item.quantity:
                    raise ValidationError(
                        f"Insufficient warehouse stock for {item.product}: "
                        f"available {wh_stock.quantity}, requested {item.quantity}"
                    )
                Stock.objects.filter(pk=wh_stock.pk).update(
                    quantity=F("quantity") - item.quantity
                )

                # Increase dept stock
                ds, _ = DepartmentStock.objects.get_or_create(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    department=locked.to_department,
                    product=item.product, uom=item.uom,
                    defaults={"quantity": 0},
                )
                DepartmentStock.objects.filter(pk=ds.pk).update(
                    quantity=F("quantity") + item.quantity
                )

            elif locked.transfer_type == "DEPT_TO_DEPT":
                # Reduce from_department stock
                try:
                    ds_from = DepartmentStock.objects.select_for_update().get(
                        company=locked.company,
                        warehouse=locked.warehouse,
                        department=locked.from_department,
                        product=item.product,
                        uom=item.uom,
                    )
                except DepartmentStock.DoesNotExist:
                    raise ValidationError(
                        f"No department stock found for {item.product} in "
                        f"{locked.from_department}: available 0, requested {item.quantity}"
                    )
                if ds_from.quantity < item.quantity:
                    raise ValidationError(
                        f"Insufficient dept stock for {item.product}: "
                        f"available {ds_from.quantity}, requested {item.quantity}"
                    )
                DepartmentStock.objects.filter(pk=ds_from.pk).update(
                    quantity=F("quantity") - item.quantity
                )

                # Increase to_department stock (same warehouse)
                ds_to, _ = DepartmentStock.objects.get_or_create(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    department=locked.to_department,
                    product=item.product,
                    uom=item.uom,
                    defaults={"quantity": 0},
                )
                DepartmentStock.objects.filter(pk=ds_to.pk).update(
                    quantity=F("quantity") + item.quantity
                )

            else:  # WH_TO_WH
                # Reduce source warehouse stock
                try:
                    src_stock = Stock.objects.select_for_update().get(
                        company=locked.company, warehouse=locked.warehouse,
                        product=item.product, uom=item.uom,
                    )
                except Stock.DoesNotExist:
                    raise ValidationError(
                        f"No warehouse stock found for {item.product} in "
                        f"{locked.warehouse}: available 0, requested {item.quantity}"
                    )
                if src_stock.quantity < item.quantity:
                    raise ValidationError(
                        f"Insufficient warehouse stock for {item.product}: "
                        f"available {src_stock.quantity}, requested {item.quantity}"
                    )
                Stock.objects.filter(pk=src_stock.pk).update(
                    quantity=F("quantity") - item.quantity
                )

                # Increase destination warehouse stock
                dst_stock, _ = Stock.objects.get_or_create(
                    company=locked.company, warehouse=locked.to_warehouse,
                    product=item.product, uom=item.uom,
                    defaults={"quantity": 0},
                )
                Stock.objects.filter(pk=dst_stock.pk).update(
                    quantity=F("quantity") + item.quantity
                )

            # Ledger entry – out from source
            StockLedgerEntry.objects.create(
                company=locked.company,
                product=item.product,
                warehouse=locked.warehouse,
                department=locked.from_department,
                transaction_type="TRANSFER_OUT",
                quantity_in=0,
                quantity_out=item.quantity,
                uom=item.uom,
                reference=f"Transfer {locked.transfer_number}",
                transaction_date=locked.transfer_date,
                created_by=user,
            )
            # Ledger entry – in at destination
            dest_wh = locked.to_warehouse if locked.transfer_type == "WH_TO_WH" else locked.warehouse
            StockLedgerEntry.objects.create(
                company=locked.company,
                product=item.product,
                warehouse=dest_wh,
                department=locked.to_department,
                transaction_type="TRANSFER_IN",
                quantity_in=item.quantity,
                quantity_out=0,
                uom=item.uom,
                reference=f"Transfer {locked.transfer_number}",
                transaction_date=locked.transfer_date,
                created_by=user,
            )

        # Box-wise: update packing boxes based on transfer direction
        if locked.delivery_mode == "box":
            from apps.delivery.models import PackingBox
            box_ids = {item.packing_box_id for item in items if item.packing_box_id}
            if box_ids:
                if locked.transfer_type == "WH_TO_WH":
                    # Physical box moves to destination warehouse
                    PackingBox.objects.filter(pk__in=box_ids).update(warehouse=locked.to_warehouse)
                elif locked.transfer_type == "WH_TO_DEPT":
                    # Items dispatched into department; mark boxes as dispatched
                    PackingBox.objects.filter(pk__in=box_ids).update(status="dispatched")
                # DEPT_TO_WH: boxes remain in the warehouse; no box update needed

        StockTransfer.all_objects.filter(pk=self.pk).update(status="completed")


class StockTransferItem(models.Model):
    transfer    = models.ForeignKey(StockTransfer, on_delete=models.CASCADE, related_name="items")
    packing_box = models.ForeignKey(
        "delivery.PackingBox", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="transfer_items"
    )
    box_number  = models.CharField(max_length=100, blank=True)
    product     = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity    = models.DecimalField(max_digits=15, decimal_places=4)
    net_weight  = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    uom         = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    remarks     = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "stock_transfer_items"

    def __str__(self):
        return f"{self.product} × {self.quantity}"


# ──────────────────────────────────────────────
# Stock Movement  (legacy – retained for compat)
# ──────────────────────────────────────────────
class StockMovement(CompanyAwareModel, BaseModel):
    MOVEMENT_TYPES = (
        ("PURCHASE_IN",       "Purchase Inward"),
        ("ISSUE_TO_DEPT",     "Issue To Department"),
        ("RETURN_FROM_DEPT",  "Return From Department"),
        ("FG_INWARD",         "Finished Goods Inward"),
        ("ADJUSTMENT",        "Adjustment"),
    )

    movement_type = models.CharField(max_length=50, choices=MOVEMENT_TYPES)
    product       = models.ForeignKey(Product, on_delete=models.PROTECT)

    from_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True,
        related_name="movement_from_wh", on_delete=models.PROTECT,
    )
    to_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True,
        related_name="movement_to_wh", on_delete=models.PROTECT,
    )
    from_department = models.ForeignKey(
        Department, null=True, blank=True,
        related_name="movement_from_dept", on_delete=models.PROTECT,
    )
    to_department = models.ForeignKey(
        Department, null=True, blank=True,
        related_name="movement_to_dept", on_delete=models.PROTECT,
    )
    quantity = models.DecimalField(max_digits=15, decimal_places=4)

    class Meta:
        db_table = "stock_movements"


# ──────────────────────────────────────────────
# Stock Ledger Entry  (immutable audit trail)
# ──────────────────────────────────────────────
class StockLedgerEntry(CompanyAwareModel, models.Model):
    TRANSACTION_TYPES = [
        ("OPENING",      "Opening Stock"),
        ("GRN",          "GRN Receipt"),
        ("TRANSFER_IN",  "Transfer In"),
        ("TRANSFER_OUT", "Transfer Out"),
        ("ADJUSTMENT",   "Adjustment"),
        ("CONSUMPTION",  "Consumption"),
        ("RETURN",       "Return"),
        ("DAMAGE",       "Damage"),
    ]

    product          = models.ForeignKey(Product, on_delete=models.PROTECT)
    warehouse        = models.ForeignKey(Warehouse, on_delete=models.PROTECT)
    department       = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT
    )
    transaction_type = models.CharField(
        max_length=20, choices=TRANSACTION_TYPES, default="GRN", db_index=True
    )
    quantity_in      = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    quantity_out     = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    unit_price       = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    uom              = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    reference        = models.CharField(max_length=255)
    transaction_date = models.DateField(null=True, blank=True)
    batch            = models.CharField(max_length=100, blank=True)
    created_at       = models.DateTimeField(auto_now_add=True)
    created_by       = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_created_by",
    )

    class Meta:
        db_table = "stock_ledger"
        ordering  = ["-created_at"]
        indexes   = [
            models.Index(fields=["company", "warehouse", "product"]),
            models.Index(fields=["company", "department"]),
            models.Index(fields=["company", "transaction_date"]),
            models.Index(fields=["transaction_type"]),
        ]

    def __str__(self):
        direction = f"+{self.quantity_in}" if self.quantity_in else f"-{self.quantity_out}"
        return f"{self.reference} | {self.product} | {direction}"


# ──────────────────────────────────────────────
# Opening Stock  (initial stock seeding)
# ──────────────────────────────────────────────
class StockOpening(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = [
        ("draft",  "Draft"),
        ("posted", "Posted"),
    ]

    opening_number = models.CharField(max_length=50, unique=True, editable=False)
    warehouse      = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="opening_stocks")
    department     = models.ForeignKey(
        Department, null=True, blank=True,
        on_delete=models.PROTECT, related_name="opening_stocks",
    )
    as_of_date     = models.DateField()
    remarks        = models.TextField(blank=True)
    status         = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    posted_by      = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="opening_stocks_posted",
    )
    posted_at      = models.DateTimeField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="stock_openings",
    )

    class Meta:
        db_table = "stock_openings"
        indexes  = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "as_of_date"]),
        ]

    def save(self, *args, **kwargs):
        if not self.opening_number:
            self.opening_number = self._generate_number()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_number():
        from django.utils.timezone import now
        prefix = now().strftime("OPS%Y%m%d")
        seq = StockOpening.all_objects.filter(opening_number__startswith=prefix).count() + 1
        return f"{prefix}{seq:04d}"

    def __str__(self):
        return self.opening_number

    @transaction.atomic
    def post(self, user=None):
        from django.utils import timezone as tz
        locked = StockOpening.all_objects.select_for_update().get(pk=self.pk)
        if locked.status == "posted":
            return
        if locked.status != "draft":
            raise ValidationError("Only draft opening stock entries can be posted.")

        items = list(self.items.select_related("product", "uom").all())
        if not items:
            raise ValidationError("Opening stock has no items.")

        for item in items:
            if locked.department:
                ds, _ = DepartmentStock.objects.get_or_create(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    department=locked.department,
                    product=item.product,
                    uom=item.uom,
                    defaults={"quantity": 0},
                )
                DepartmentStock.objects.filter(pk=ds.pk).update(
                    quantity=F("quantity") + item.quantity
                )
            else:
                wh_stock, _ = Stock.objects.get_or_create(
                    company=locked.company,
                    warehouse=locked.warehouse,
                    product=item.product,
                    uom=item.uom,
                    defaults={"quantity": 0},
                )
                Stock.objects.filter(pk=wh_stock.pk).update(
                    quantity=F("quantity") + item.quantity
                )

            StockLedgerEntry.objects.create(
                company=locked.company,
                product=item.product,
                warehouse=locked.warehouse,
                department=locked.department,
                transaction_type="OPENING",
                quantity_in=item.quantity,
                quantity_out=0,
                unit_price=item.unit_price,
                uom=item.uom,
                reference=f"Opening Stock {locked.opening_number}",
                transaction_date=locked.as_of_date,
                created_by=user,
            )

        StockOpening.all_objects.filter(pk=self.pk).update(
            status="posted",
            posted_by=user,
            posted_at=tz.now(),
        )


# ──────────────────────────────────────────────
# Stock Reservation  (SO-based BOM reservations)
# ──────────────────────────────────────────────
class StockReservation(CompanyAwareModel, BaseModel):
    """
    Tracks raw-material qty reserved for an approved Sales Order based on BOM.
    Released when the SO is cancelled or completed.
    """
    sales_order = models.ForeignKey(
        'sales.SalesOrder', on_delete=models.CASCADE, related_name='stock_reservations'
    )
    sales_order_item = models.ForeignKey(
        'sales.SalesOrderItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='stock_reservations'
    )
    product     = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='so_reservations')
    uom         = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name='so_reservations')
    reserved_qty = models.DecimalField(max_digits=15, decimal_places=4)
    is_released  = models.BooleanField(default=False, db_index=True)
    released_at  = models.DateTimeField(null=True, blank=True)
    released_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='released_reservations'
    )
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'stock_reservations'
        indexes = [
            models.Index(fields=['company', 'product', 'is_released']),
            models.Index(fields=['company', 'sales_order']),
        ]

    def __str__(self):
        return f"{self.sales_order_id} → {self.product.name} {self.reserved_qty} {self.uom.code}"


class StockOpeningItem(models.Model):
    opening    = models.ForeignKey(StockOpening, on_delete=models.CASCADE, related_name="items")
    product    = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity   = models.DecimalField(max_digits=15, decimal_places=4)
    unit_price = models.DecimalField(max_digits=15, decimal_places=4, null=True, blank=True)
    uom        = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)

    class Meta:
        db_table       = "stock_opening_items"
        unique_together = [("opening", "product", "uom")]

    def __str__(self):
        return f"{self.product} × {self.quantity} {self.uom}"
