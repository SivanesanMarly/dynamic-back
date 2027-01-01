from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import BaseModel, CompanyAwareModel
from apps.product.models import Product, UnitOfMeasure
from apps.inventory.models import Warehouse


def _next_code(model, company, prefix, field="code", width=4):
    """
    Generate the next running code for a company, e.g. JWK-0001.
    Uses all_objects so soft-deleted rows never cause a duplicate code.
    """
    last = (
        model.all_objects.filter(company=company)
        .order_by("-id")
        .values_list(field, flat=True)
        .first()
    )
    number = 1
    if last and "-" in last:
        try:
            number = int(last.rsplit("-", 1)[1]) + 1
        except ValueError:
            number = model.all_objects.filter(company=company).count() + 1
    code = f"{prefix}-{number:0{width}d}"
    while model.all_objects.filter(company=company, **{field: code}).exists():
        number += 1
        code = f"{prefix}-{number:0{width}d}"
    return code


# ─────────────────────────────────────────────────────────────
# 1. Job Work Category  (Weaving, Dyeing, Painting & Printing,
#    Cutting & Assembly).  `sequence` fixes the process order.
# ─────────────────────────────────────────────────────────────
class JobWorkCategory(CompanyAwareModel, BaseModel):
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20)
    sequence = models.PositiveSmallIntegerField(
        help_text="Process order. 1 = first stage (Weaving), 2 = Dyeing ..."
    )
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_categories"
        ordering = ["sequence", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=Q(is_deleted=False),
                name="uniq_jw_category_code_per_company",
            ),
            models.UniqueConstraint(
                fields=["company", "sequence"],
                condition=Q(is_deleted=False),
                name="uniq_jw_category_sequence_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.sequence}. {self.name}"


# ─────────────────────────────────────────────────────────────
# 2. Job Work Type  (e.g. Reactive Dyeing, Cut & Mount, Soldering)
# ─────────────────────────────────────────────────────────────
class JobWorkType(CompanyAwareModel, BaseModel):
    category = models.ForeignKey(
        JobWorkCategory, on_delete=models.PROTECT, related_name="types"
    )
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=30)
    uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        related_name="job_work_types",
        help_text="Unit this work is charged in (pcs, kg, roll ...)",
    )
    default_rate = models.DecimalField(
        max_digits=15, decimal_places=4, default=Decimal("0"),
        help_text="Used when a worker has no special rate.",
    )
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_types"
        ordering = ["category__sequence", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=Q(is_deleted=False),
                name="uniq_jw_type_code_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.category.name} – {self.name}"


# ─────────────────────────────────────────────────────────────
# 3. Job Worker master  (outside persons who do the work)
# ─────────────────────────────────────────────────────────────
class JobWorker(CompanyAwareModel, BaseModel):
    worker_code = models.CharField(max_length=30, blank=True)
    name = models.CharField(max_length=255, db_index=True)
    contact_person = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=20)
    alternate_phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)

    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    pincode = models.CharField(max_length=10, blank=True)

    gst_number = models.CharField(max_length=20, blank=True)
    pan_number = models.CharField(max_length=15, blank=True)

    bank_name = models.CharField(max_length=255, blank=True)
    bank_account_number = models.CharField(max_length=50, blank=True)
    bank_ifsc = models.CharField(max_length=20, blank=True)

    categories = models.ManyToManyField(
        JobWorkCategory,
        blank=True,
        related_name="workers",
        help_text="Categories this worker is able to do.",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="linked_job_workers",
        help_text="Interlinked External Warehouse (Workshop) for this job worker.",
    )
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = "jobwork_workers"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "worker_code"],
                condition=Q(is_deleted=False),
                name="uniq_jw_worker_code_per_company",
            ),
        ]
        indexes = [models.Index(fields=["company", "name"])]

    def save(self, *args, **kwargs):
        if not self.worker_code and self.company_id:
            self.worker_code = _next_code(
                JobWorker, self.company, "JWK", field="worker_code"
            )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.worker_code} · {self.name}"


# ─────────────────────────────────────────────────────────────
# 4. Job Worker Rate  (rate per worker per work type)
# ─────────────────────────────────────────────────────────────
class JobWorkerRate(CompanyAwareModel, BaseModel):
    worker = models.ForeignKey(
        JobWorker, on_delete=models.CASCADE, related_name="rates"
    )
    job_type = models.ForeignKey(
        JobWorkType, on_delete=models.PROTECT, related_name="worker_rates"
    )
    rate = models.DecimalField(max_digits=15, decimal_places=4)
    effective_date = models.DateField()
    expiry_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_worker_rates"
        ordering = ["worker__name", "job_type__name", "-effective_date"]
        indexes = [
            models.Index(fields=["company", "worker", "job_type"]),
            models.Index(fields=["effective_date"]),
        ]

    def clean(self):
        super().clean()
        if self.rate is not None and self.rate < 0:
            raise ValidationError({"rate": "Rate cannot be negative."})
        if self.expiry_date and self.effective_date and self.expiry_date < self.effective_date:
            raise ValidationError({"expiry_date": "Expiry date cannot be before effective date."})

    def __str__(self):
        return f"{self.worker.name} – {self.job_type.name} @ {self.rate}"


# ─────────────────────────────────────────────────────────────
# 5. Item Roll Spec  (inches per roll differs for every item)
#    Used in Phase 4 to calculate rolls required.
# ─────────────────────────────────────────────────────────────
class ItemRollSpec(CompanyAwareModel, BaseModel):
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="roll_specs"
    )
    inches_per_roll = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Total inches available in one roll of this item.",
    )
    open_end_margin_inches = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("1"),
        help_text="Extra inches added for open-end zips.",
    )
    close_end_margin_inches = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("1.5"),
        help_text="Extra inches added for close-end zips.",
    )
    extra_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("2"),
        help_text="Extra rolls percentage added for safety (e.g. 2 = 2%).",
    )
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_item_roll_specs"
        ordering = ["product__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "product"],
                condition=Q(is_deleted=False),
                name="uniq_jw_roll_spec_per_product",
            ),
        ]

    def clean(self):
        super().clean()
        if self.inches_per_roll is not None and self.inches_per_roll <= 0:
            raise ValidationError({"inches_per_roll": "Inches per roll must be greater than zero."})

    def __str__(self):
        return f"{self.product.name}: {self.inches_per_roll} in/roll"


# ═════════════════════════════════════════════════════════════
#  PHASE 2 – Job Work Order, Stages, Activity log
# ═════════════════════════════════════════════════════════════
class JobWorkOrder(CompanyAwareModel, BaseModel):
    """
    One job work order = one customer order line (or part of it) that
    could not be served from stock.  It owns the process stages
    (Weaving -> Dyeing -> Painting/Printing -> Cutting & Assembly).
    """

    STATUS_PENDING = "pending"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_COMPLETED = "completed"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Not Started"),
        (STATUS_IN_PROGRESS, "In Progress"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    DELIVERY_PARTIAL = "partial"
    DELIVERY_FULL = "full"
    DELIVERY_MODE_CHOICES = (
        (DELIVERY_PARTIAL, "Deliver stock part now, balance after job work"),
        (DELIVERY_FULL, "Deliver everything together after job work"),
    )

    MODE_EXTERNAL = "external"
    MODE_INTERNAL = "internal"
    JOB_WORK_MODE_CHOICES = (
        (MODE_EXTERNAL, "External Job Work"),
        (MODE_INTERNAL, "Internal Job Work"),
    )

    WH_STATUS_PENDING = "pending"
    WH_STATUS_READY = "material_ready"
    WH_STATUS_DISPATCHED = "dispatched"
    WH_STATUS_PARTIAL_RECEIVED = "partial_received"
    WH_STATUS_RECEIVED = "received"
    WAREHOUSE_STATUS_CHOICES = (
        (WH_STATUS_PENDING, "Pending Material Check"),
        (WH_STATUS_READY, "Material Ready for Dispatch"),
        (WH_STATUS_DISPATCHED, "Material Dispatched"),
        (WH_STATUS_PARTIAL_RECEIVED, "Partially Received"),
        (WH_STATUS_RECEIVED, "Received in Warehouse"),
    )

    MGR_STATUS_NOT_STARTED = "not_started"
    MGR_STATUS_ASSIGNED = "assigned"
    MGR_STATUS_IN_PROGRESS = "in_progress"
    MGR_STATUS_QC_PENDING = "qc_pending"
    MGR_STATUS_COMPLETED = "completed"
    MGR_STATUS_ON_HOLD = "on_hold"
    MANAGER_STATUS_CHOICES = (
        (MGR_STATUS_NOT_STARTED, "Not Started"),
        (MGR_STATUS_ASSIGNED, "Workers Assigned"),
        (MGR_STATUS_IN_PROGRESS, "Work In Progress"),
        (MGR_STATUS_QC_PENDING, "QC / Verification Pending"),
        (MGR_STATUS_COMPLETED, "Stage Work Completed"),
        (MGR_STATUS_ON_HOLD, "On Hold"),
    )

    order_number = models.CharField(max_length=30, blank=True)
    job_work_mode = models.CharField(
        max_length=12,
        choices=JOB_WORK_MODE_CHOICES,
        default=MODE_EXTERNAL,
        db_index=True,
        help_text="External = outside job worker/vendor; Internal = in-house factory department/floor.",
    )
    warehouse = models.ForeignKey(
        "inventory.Warehouse",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="job_work_orders",
        help_text="Assigned Internal or External Warehouse for this Job Work Order.",
    )
    department = models.ForeignKey(
        "inventory.Department",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="job_work_orders",
        help_text="Optional internal factory department / floor for Internal Job Work.",
    )

    sales_order = models.ForeignKey(
        "sales.SalesOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="job_work_orders"
    )
    sales_order_item = models.ForeignKey(
        "sales.SalesOrderItem", null=True, blank=True, on_delete=models.PROTECT, related_name="job_work_orders"
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="job_work_orders"
    )
    uom = models.ForeignKey(
        UnitOfMeasure, on_delete=models.PROTECT, related_name="job_work_orders"
    )

    ordered_qty = models.DecimalField(
        max_digits=15, decimal_places=4,
        help_text="Quantity on the customer order line when this job order was made.",
    )
    qty_from_stock = models.DecimalField(
        max_digits=15, decimal_places=4, default=Decimal("0"),
        help_text="Part of the line that will be given from stock.",
    )
    qty_for_job_work = models.DecimalField(
        max_digits=15, decimal_places=4,
        help_text="Part of the line that must be made through job work.",
    )
    stock_available_at_creation = models.DecimalField(
        max_digits=15, decimal_places=4, default=Decimal("0"),
        help_text="Available stock seen by the user when the order was created.",
    )

    delivery_mode = models.CharField(
        max_length=10, choices=DELIVERY_MODE_CHOICES, default=DELIVERY_PARTIAL
    )
    order_date = models.DateField(default=timezone.localdate, db_index=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=15, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True
    )
    assigned_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="allocated_jobwork_orders",
        help_text="Company members allocated by super admin / admin to view and work on this job order.",
    )
    warehouse_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="warehouse_jobwork_orders",
        help_text="Warehouse staff allocated to manage material dispatch, stock issue, and receipts for this order.",
    )
    manager_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="manager_jobwork_orders",
        help_text="Managers allocated to coordinate workers, stages, and production status updates for this order.",
    )

    warehouse_status = models.CharField(
        max_length=20, choices=WAREHOUSE_STATUS_CHOICES, default=WH_STATUS_PENDING, db_index=True
    )
    warehouse_status_note = models.CharField(max_length=255, blank=True)
    warehouse_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="warehouse_updated_jobwork_orders",
    )
    warehouse_updated_at = models.DateTimeField(null=True, blank=True)

    manager_status = models.CharField(
        max_length=20, choices=MANAGER_STATUS_CHOICES, default=MGR_STATUS_NOT_STARTED, db_index=True
    )
    manager_status_note = models.CharField(max_length=255, blank=True)
    manager_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="manager_updated_jobwork_orders",
    )
    manager_updated_at = models.DateTimeField(null=True, blank=True)

    is_forced_order = models.BooleanField(
        default=False, db_index=True,
        help_text="True when Admin force-placed this order even though product/stock was not available.",
    )
    force_reason = models.CharField(max_length=255, blank=True)
    forced_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="forced_job_work_orders",
    )
    forced_at = models.DateTimeField(null=True, blank=True)

    is_highlighted = models.BooleanField(
        default=False, db_index=True,
        help_text="Highlighted by Admin to track priority / ongoing job works.",
    )
    highlight_note = models.CharField(max_length=255, blank=True)

    migrated_from_order = models.ForeignKey(
        "self", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="migrated_orders",
        help_text="Original Job Work Order when split/migrated mid-way between Internal and External.",
    )
    migrated_from_mode = models.CharField(
        max_length=12, choices=JOB_WORK_MODE_CHOICES, blank=True,
        help_text="Previous mode (Internal or External) before mid-way migration.",
    )
    migrated_at = models.DateTimeField(null=True, blank=True)
    migrated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="migrated_job_work_orders",
    )
    migration_reason = models.CharField(max_length=255, blank=True)

    remarks = models.TextField(blank=True)

    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="cancelled_job_work_orders",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_orders"
        ordering = ["-order_date", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "order_number"],
                condition=Q(is_deleted=False),
                name="uniq_jw_order_number_per_company",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "job_work_mode"]),
            models.Index(fields=["company", "order_date"]),
            models.Index(fields=["company", "sales_order"]),
            models.Index(fields=["company", "warehouse_status"]),
            models.Index(fields=["company", "manager_status"]),
            models.Index(fields=["company", "is_forced_order"]),
        ]

    def save(self, *args, **kwargs):
        if not self.order_number and (self.company_id or kwargs.get("company")):
            company = self.company if self.company_id else kwargs.get("company")
            year = timezone.now().year
            prefix = f"JWO-{year}"
            last = (
                JobWorkOrder.all_objects.filter(
                    company=company, order_number__startswith=f"{prefix}-"
                )
                .order_by("-order_number")
                .values_list("order_number", flat=True)
                .first()
            )
            number = 1
            if last:
                try:
                    number = int(last.rsplit("-", 1)[1]) + 1
                except ValueError:
                    number = 1
            self.order_number = f"{prefix}-{number:04d}"
        super().save(*args, **kwargs)

    @property
    def is_closed(self):
        return self.status in (self.STATUS_COMPLETED, self.STATUS_CANCELLED)

    def __str__(self):
        return self.order_number or f"JWO#{self.pk}"


class JobWorkStage(models.Model):
    """
    One process step of a job work order.  Quantity and unit are set by the
    user for every stage (weaving may be in rolls, cutting in pieces ...).
    """

    STATUS_LOCKED = "locked"
    STATUS_READY = "ready"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_COMPLETED = "completed"
    STATUS_SKIPPED = "skipped"
    STATUS_CHOICES = (
        (STATUS_LOCKED, "Locked"),
        (STATUS_READY, "Ready"),
        (STATUS_IN_PROGRESS, "In Progress"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_SKIPPED, "Skipped"),
    )

    SKIP_NOT_REQUIRED = "not_required"
    SKIP_ALREADY_DONE = "already_finished"
    SKIP_OTHER = "other"
    SKIP_REASON_CHOICES = (
        (SKIP_NOT_REQUIRED, "Not needed for this item"),
        (SKIP_ALREADY_DONE, "Already finished"),
        (SKIP_OTHER, "Other"),
    )

    job_order = models.ForeignKey(
        JobWorkOrder, on_delete=models.CASCADE, related_name="stages"
    )
    category = models.ForeignKey(
        JobWorkCategory, on_delete=models.PROTECT, related_name="stages"
    )
    sequence = models.PositiveSmallIntegerField()
    status = models.CharField(
        max_length=15, choices=STATUS_CHOICES, default=STATUS_LOCKED, db_index=True
    )

    planned_qty = models.DecimalField(
        max_digits=15, decimal_places=4, null=True, blank=True
    )
    uom = models.ForeignKey(
        UnitOfMeasure, null=True, blank=True,
        on_delete=models.PROTECT, related_name="job_work_stages",
    )
    completed_qty = models.DecimalField(
        max_digits=15, decimal_places=4, null=True, blank=True
    )
    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    started_at = models.DateTimeField(null=True, blank=True)

    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="completed_job_work_stages",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completion_remarks = models.CharField(max_length=255, blank=True)

    skipped_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="skipped_job_work_stages",
    )
    skipped_at = models.DateTimeField(null=True, blank=True)
    skip_reason_type = models.CharField(
        max_length=20, choices=SKIP_REASON_CHOICES, blank=True
    )
    skip_reason = models.CharField(max_length=255, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "jobwork_stages"
        ordering = ["sequence", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["job_order", "category"], name="uniq_jw_stage_per_category"
            ),
        ]

    @property
    def is_done(self):
        return self.status in (self.STATUS_COMPLETED, self.STATUS_SKIPPED)

    def __str__(self):
        return f"{self.job_order} · {self.category.name} · {self.status}"


class JobWorkLog(models.Model):
    """Simple activity trail: who did what and when."""

    job_order = models.ForeignKey(
        JobWorkOrder, on_delete=models.CASCADE, related_name="logs"
    )
    stage = models.ForeignKey(
        JobWorkStage, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="logs",
    )
    action = models.CharField(max_length=40)
    message = models.CharField(max_length=500)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="job_work_logs",
    )
    performed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "jobwork_logs"
        ordering = ["-performed_at", "-id"]

    def __str__(self):
        return f"{self.job_order} - {self.action}"


# Phase 3-7 operational records. Optional delivery_challan FK links with legacy delivery challans.
class JobWorkAssignment(models.Model):
    STATUS_OPEN = "open"
    STATUS_PARTIAL = "partial"
    STATUS_RECEIVED = "received"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_OPEN, "Open"),
        (STATUS_PARTIAL, "Partially Received"),
        (STATUS_RECEIVED, "Received"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    stage = models.ForeignKey(JobWorkStage, on_delete=models.CASCADE, related_name="assignments")
    worker = models.ForeignKey(JobWorker, on_delete=models.PROTECT, related_name="assignments")
    job_type = models.ForeignKey(JobWorkType, on_delete=models.PROTECT, related_name="assignments")
    assigned_qty = models.DecimalField(max_digits=15, decimal_places=4)
    rate = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    assigned_date = models.DateField(default=timezone.localdate, db_index=True)
    due_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "jobwork_assignments"
        ordering = ["-assigned_date", "-created_at", "-id"]

    def __str__(self):
        return f"Assignment #{self.pk} · {self.worker.name}"


class JobWorkIssue(CompanyAwareModel, BaseModel):
    issue_number = models.CharField(max_length=40, blank=True)
    assignment = models.ForeignKey(JobWorkAssignment, on_delete=models.PROTECT, related_name="issues")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="jobwork_issues")
    issue_date = models.DateField(default=timezone.localdate)
    expected_return_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, default="issued")
    transport_name = models.CharField(max_length=120, blank=True)
    lr_number = models.CharField(max_length=60, blank=True)
    vehicle_number = models.CharField(max_length=40, blank=True)
    driver_name = models.CharField(max_length=120, blank=True)
    delivery_challan = models.ForeignKey(
        "delivery.JobWorkChallan",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="jobwork_issues",
    )
    remarks = models.TextField(blank=True)
    is_forced = models.BooleanField(default=False, db_index=True)
    force_reason = models.CharField(max_length=255, blank=True)
    forced_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="forced_jobwork_issues",
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="posted_jobwork_issues",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    defer_inventory_update = models.BooleanField(
        default=False,
        help_text="If True, stock adjustment is held until challan return / receipt reconciliation.",
    )
    inventory_reconciled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "jobwork_issues"
        ordering = ["-issue_date", "-id"]

    def save(self, *args, **kwargs):
        if not self.issue_number and self.company_id:
            self.issue_number = _next_code(JobWorkIssue, self.company, "JWI", field="issue_number")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.issue_number or f"JWI#{self.pk}"


class JobWorkIssueLine(models.Model):
    issue = models.ForeignKey(JobWorkIssue, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    qty = models.DecimalField(max_digits=15, decimal_places=4)
    shortage_qty = models.DecimalField(
        max_digits=15, decimal_places=4, default=Decimal("0"),
        help_text="Unstocked shortage quantity when Admin force-issues without full warehouse stock.",
    )
    rolls_issued = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    pullers_issued = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    deduction_rate = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))

    class Meta:
        db_table = "jobwork_issue_lines"


class JobWorkStageReceipt(CompanyAwareModel, BaseModel):
    receipt_number = models.CharField(max_length=40, blank=True)
    assignment = models.ForeignKey(JobWorkAssignment, on_delete=models.PROTECT, related_name="receipts")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="jobwork_receipts")
    output_product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="jobwork_outputs")
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    receipt_date = models.DateField(default=timezone.localdate)
    good_qty = models.DecimalField(max_digits=15, decimal_places=4)
    waste_qty = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    rejected_qty = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    damaged_qty = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0"),
        help_text="Damaged / defective out-product pieces returned by worker (not added to good stock).",
    )
    missing_qty = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0"),
        help_text="Missing / short-returned out-product pieces not received from worker.",
    )
    damage_deduction_rate = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0"),
        help_text="Optional deduction rate (₹/unit) applied per damaged piece.",
    )
    missing_deduction_rate = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0"),
        help_text="Optional deduction rate (₹/unit) applied per missing piece.",
    )
    damage_notes = models.CharField(max_length=255, blank=True)
    damage_report = models.TextField(
        blank=True,
        help_text="Detailed damage inspection report for this split receipt.",
    )
    damage_photo = models.FileField(
        upload_to="jobwork/damage_photos/%Y/%m/",
        null=True,
        blank=True,
        help_text="Uploaded photo evidence of damaged goods on this receive DC.",
    )
    split_number = models.PositiveIntegerField(
        default=1,
        help_text="Split batch sequence number (1, 2, 3...) for partial / split receipts.",
    )
    rolls_used = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    pullers_used = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    remarks = models.TextField(blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="received_jobwork_receipts",
    )

    class Meta:
        db_table = "jobwork_receipts"
        ordering = ["-receipt_date", "-id"]

    def save(self, *args, **kwargs):
        if not self.receipt_number and self.company_id:
            self.receipt_number = _next_code(JobWorkStageReceipt, self.company, "JWR", field="receipt_number")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.receipt_number or f"JWR#{self.pk}"


class JobWorkShortage(models.Model):
    assignment = models.ForeignKey(JobWorkAssignment, on_delete=models.CASCADE, related_name="shortages")
    receipt = models.ForeignKey(
        JobWorkStageReceipt, null=True, blank=True, on_delete=models.SET_NULL, related_name="shortages"
    )
    shortage_date = models.DateField(default=timezone.localdate, db_index=True)
    material_name = models.CharField(max_length=150)
    issued_qty = models.DecimalField(max_digits=15, decimal_places=4)
    used_qty = models.DecimalField(max_digits=15, decimal_places=4)
    shortage_qty = models.DecimalField(max_digits=15, decimal_places=4)
    deduction_rate = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    deduction_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    is_waived = models.BooleanField(default=False)
    waive_reason = models.CharField(max_length=255, blank=True)
    waived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="waived_jobwork_shortages",
    )
    waived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "jobwork_shortages"
        ordering = ["-shortage_date", "-id"]


class JobWorkJobSheet(models.Model):
    ZIP_END_NONE = "none"
    ZIP_END_OPEN = "open_end"
    ZIP_END_CLOSE = "close_end"
    ZIP_END_CHOICES = (
        (ZIP_END_NONE, "Standard (No Margin)"),
        (ZIP_END_OPEN, "Open-End Zip Margin"),
        (ZIP_END_CLOSE, "Close-End Zip Margin"),
    )

    stage = models.OneToOneField(JobWorkStage, on_delete=models.CASCADE, related_name="job_sheet")
    bom = models.ForeignKey("bom.BOM", null=True, blank=True, on_delete=models.SET_NULL)
    sheet_date = models.DateField(default=timezone.localdate, db_index=True)
    zip_end_type = models.CharField(max_length=15, choices=ZIP_END_CHOICES, default=ZIP_END_NONE)
    margin_inches = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"))
    cut_length_inches = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    total_inches = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0"))
    inches_per_roll = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    rolls_required = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    extra_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    rolls_with_extra = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    generated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "jobwork_job_sheets"
        ordering = ["-sheet_date", "-generated_at", "-id"]


class JobWorkJobSheetLine(models.Model):
    job_sheet = models.ForeignKey(JobWorkJobSheet, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    uom = models.CharField(max_length=10)
    qty_per_unit = models.DecimalField(max_digits=15, decimal_places=4)
    required_qty = models.DecimalField(max_digits=15, decimal_places=4)

    class Meta:
        db_table = "jobwork_job_sheet_lines"


class JobWorkBill(CompanyAwareModel, BaseModel):
    STATUS_DRAFT = "draft"
    STATUS_APPROVED = "approved"
    STATUS_PARTIALLY_PAID = "partially_paid"
    STATUS_PAID = "paid"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_DRAFT, "Draft"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_PARTIALLY_PAID, "Partially Paid"),
        (STATUS_PAID, "Paid"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    bill_number = models.CharField(max_length=40, blank=True)
    worker = models.ForeignKey(JobWorker, on_delete=models.PROTECT, related_name="bills")
    bill_date = models.DateField(default=timezone.localdate)
    gross_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    deduction_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    gst_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    tds_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    tds_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    payable_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    paid_amount = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0"),
        help_text="Cumulative paid + TDS settled across multi-term payments on this bill.",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_jobwork_bills",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="paid_jobwork_bills",
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_mode = models.CharField(max_length=40, blank=True)
    payment_reference = models.CharField(max_length=120, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="jobwork_bills",
    )
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = "jobwork_bills"
        ordering = ["-bill_date", "-id"]

    @property
    def balance_amount(self):
        return max(Decimal("0"), (self.payable_amount or Decimal("0")) - (self.paid_amount or Decimal("0")))

    def save(self, *args, **kwargs):
        if not self.bill_number and self.company_id:
            self.bill_number = _next_code(JobWorkBill, self.company, "JWB", field="bill_number")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.bill_number or f"JWB#{self.pk}"


class JobWorkBillLine(models.Model):
    bill = models.ForeignKey(JobWorkBill, on_delete=models.CASCADE, related_name="lines")
    assignment = models.ForeignKey(JobWorkAssignment, on_delete=models.PROTECT, related_name="bill_lines")
    receipt = models.ForeignKey(JobWorkStageReceipt, on_delete=models.PROTECT, related_name="bill_lines")
    qty = models.DecimalField(max_digits=15, decimal_places=4)
    rate = models.DecimalField(max_digits=15, decimal_places=4)
    amount = models.DecimalField(max_digits=15, decimal_places=4)
    deduction = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))

    class Meta:
        db_table = "jobwork_bill_lines"
        ordering = ["id"]

    def __str__(self):
        return f"Bill line {self.pk}"


# ─────────────────────────────────────────────────────────────
# Multi-Term Payment Schedule & Payment Ledger for Work Orders
# ─────────────────────────────────────────────────────────────
class JobWorkPaymentTerm(CompanyAwareModel, BaseModel):
    """Planned multi-term payment milestone on a Job Work Order (e.g., 30% Advance / 40% Mid / 30% Final)."""

    STATUS_PENDING = "pending"
    STATUS_PARTIAL = "partial"
    STATUS_PAID = "paid"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_PARTIAL, "Partially Paid"),
        (STATUS_PAID, "Paid"),
    )

    job_order = models.ForeignKey(
        JobWorkOrder, on_delete=models.CASCADE, related_name="payment_terms"
    )
    worker = models.ForeignKey(
        JobWorker, null=True, blank=True, on_delete=models.SET_NULL, related_name="payment_terms"
    )
    sequence = models.PositiveSmallIntegerField(default=1)
    term_label = models.CharField(max_length=120)
    percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    planned_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    paid_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    due_date = models.DateField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "jobwork_payment_terms"
        ordering = ["sequence", "id"]
        indexes = [
            models.Index(fields=["company", "job_order"]),
            models.Index(fields=["company", "status"]),
        ]

    @property
    def balance_amount(self):
        return max(Decimal("0"), (self.planned_amount or Decimal("0")) - (self.paid_amount or Decimal("0")))

    def __str__(self):
        return f"{self.job_order.order_number} · {self.term_label}"


class JobWorkPayment(CompanyAwareModel, BaseModel):
    """
    Individual payment release (Advance, Term/Installment, or Final Settlement)
    linked to a Job Work Order and/or an approved Worker Bill.
    """

    TYPE_ADVANCE = "advance"
    TYPE_INSTALLMENT = "installment"
    TYPE_FINAL = "final"
    TYPE_CHOICES = (
        (TYPE_ADVANCE, "Advance Payment"),
        (TYPE_INSTALLMENT, "Term / Part Payment"),
        (TYPE_FINAL, "Final Settlement"),
    )

    STATUS_POSTED = "posted"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_POSTED, "Posted"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    payment_number = models.CharField(max_length=40, blank=True)
    job_order = models.ForeignKey(
        JobWorkOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    bill = models.ForeignKey(
        JobWorkBill, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    payment_term = models.ForeignKey(
        JobWorkPaymentTerm, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments"
    )
    worker = models.ForeignKey(
        JobWorker, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    payment_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_INSTALLMENT, db_index=True)
    term_label = models.CharField(max_length=120, blank=True)
    payment_date = models.DateField(default=timezone.localdate, db_index=True)
    amount = models.DecimalField(max_digits=15, decimal_places=4)
    tds_amount = models.DecimalField(max_digits=15, decimal_places=4, default=Decimal("0"))
    payment_mode = models.CharField(max_length=40, default="NEFT")
    payment_reference = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default=STATUS_POSTED, db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recorded_jobwork_payments",
    )
    cancel_reason = models.CharField(max_length=255, blank=True)
    remarks = models.CharField(max_length=255, blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="jobwork_payments",
    )

    class Meta:
        db_table = "jobwork_payments"
        ordering = ["-payment_date", "-id"]
        indexes = [
            models.Index(fields=["company", "payment_date"]),
            models.Index(fields=["company", "job_order"]),
            models.Index(fields=["company", "bill"]),
            models.Index(fields=["company", "worker"]),
        ]

    @property
    def total_settled(self):
        return (self.amount or Decimal("0")) + (self.tds_amount or Decimal("0"))

    def save(self, *args, **kwargs):
        if not self.payment_number and self.company_id:
            self.payment_number = _next_code(JobWorkPayment, self.company, "JWP", field="payment_number")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.payment_number or f"JWP#{self.pk}"


