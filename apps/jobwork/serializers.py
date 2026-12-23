from rest_framework import serializers

from .models import (
    ItemRollSpec,
    JobWorker,
    JobWorkCategory,
    JobWorkerRate,
    JobWorkLog,
    JobWorkOrder,
    JobWorkStage,
    JobWorkType,
    JobWorkAssignment, JobWorkIssue, JobWorkStageReceipt, JobWorkShortage,
    JobWorkJobSheet, JobWorkBill,
)


class JobWorkAssignmentSerializer(serializers.ModelSerializer):
    worker_name = serializers.CharField(source="worker.name", read_only=True)
    job_type_name = serializers.CharField(source="job_type.name", read_only=True)
    received_qty = serializers.SerializerMethodField()
    class Meta:
        model = JobWorkAssignment
        fields = "__all__"
        read_only_fields = ["status", "created_at", "updated_at"]
    def get_received_qty(self, obj):
        from django.db.models import Sum
        return obj.receipts.aggregate(total=Sum("good_qty"))["total"] or 0


class JobWorkIssueSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobWorkIssue
        fields = "__all__"


class JobWorkStageReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobWorkStageReceipt
        fields = "__all__"


class JobWorkShortageSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobWorkShortage
        fields = "__all__"


class JobWorkJobSheetSerializer(serializers.ModelSerializer):
    lines = serializers.SerializerMethodField()
    class Meta:
        model = JobWorkJobSheet
        fields = "__all__"
    def get_lines(self, obj):
        return [{"product": x.product_id, "product_name": x.product.name, "uom": x.uom,
                 "qty_per_unit": x.qty_per_unit, "required_qty": x.required_qty} for x in obj.lines.select_related("product")]


class JobWorkBillSerializer(serializers.ModelSerializer):
    lines = serializers.SerializerMethodField()
    class Meta:
        model = JobWorkBill
        fields = "__all__"
    def get_lines(self, obj):
        return [{"receipt": x.receipt_id, "qty": x.qty, "rate": x.rate, "amount": x.amount,
                 "deduction": x.deduction} for x in obj.lines.all()]


class CompanyCheckedSerializer(serializers.ModelSerializer):
    """
    Base serializer: makes sure every related object that is sent in the
    request belongs to the user's current company.
    """

    company_checked_fields = ()

    def _company(self):
        request = self.context.get("request")
        return getattr(request, "company", None)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        company = self._company()
        if company:
            for name in self.company_checked_fields:
                value = attrs.get(name)
                if value is None:
                    continue
                items = value if isinstance(value, (list, tuple)) else [value]
                for obj in items:
                    if getattr(obj, "company_id", company.id) != company.id:
                        raise serializers.ValidationError(
                            {name: "Selected value belongs to another company."}
                        )
        return attrs


# ── Category ────────────────────────────────────────────────
class JobWorkCategorySerializer(serializers.ModelSerializer):
    type_count = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkCategory
        fields = [
            "id", "name", "code", "sequence", "description",
            "is_active", "type_count", "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]
        # unique-together checks are done in the DB constraint; skip DRF's
        # auto validators because the constraints are conditional.
        validators = []

    def get_type_count(self, obj):
        return obj.types.count()

    def validate_code(self, value):
        return (value or "").strip().upper()

    def _check_unique(self, attrs, field, label):
        request = self.context.get("request")
        company = getattr(request, "company", None)
        value = attrs.get(field)
        if company is None or value in (None, ""):
            return
        qs = JobWorkCategory.objects.filter(company=company, **{field: value})
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({field: f"{label} already exists."})

    def validate(self, attrs):
        self._check_unique(attrs, "code", "This code")
        self._check_unique(attrs, "sequence", "This sequence number")
        return attrs


# ── Type ────────────────────────────────────────────────────
class JobWorkTypeSerializer(CompanyCheckedSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    category_sequence = serializers.IntegerField(source="category.sequence", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    company_checked_fields = ("category", "uom")

    class Meta:
        model = JobWorkType
        fields = [
            "id", "category", "category_name", "category_sequence",
            "name", "code", "uom", "uom_code", "default_rate",
            "description", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]
        validators = []

    def validate_code(self, value):
        return (value or "").strip().upper()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        company = self._company()
        code = attrs.get("code")
        if company and code:
            qs = JobWorkType.objects.filter(company=company, code=code)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({"code": "This code already exists."})
        if attrs.get("default_rate") is not None and attrs["default_rate"] < 0:
            raise serializers.ValidationError({"default_rate": "Rate cannot be negative."})
        return attrs


# ── Worker ──────────────────────────────────────────────────
class JobWorkerSerializer(CompanyCheckedSerializer):
    categories = serializers.PrimaryKeyRelatedField(
        many=True, queryset=JobWorkCategory.objects.all(), required=False
    )
    category_names = serializers.SerializerMethodField()
    company_checked_fields = ("categories",)

    class Meta:
        model = JobWorker
        fields = [
            "id", "worker_code", "name", "contact_person",
            "phone", "alternate_phone", "email",
            "address", "city", "state", "pincode",
            "gst_number", "pan_number",
            "bank_name", "bank_account_number", "bank_ifsc",
            "categories", "category_names", "remarks",
            "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["worker_code", "created_at", "updated_at"]
        validators = []

    def get_category_names(self, obj):
        return [c.name for c in obj.categories.all()]

    def validate_gst_number(self, value):
        value = (value or "").strip().upper()
        if value and len(value) != 15:
            raise serializers.ValidationError("GST number must be 15 characters.")
        return value

    def validate_pan_number(self, value):
        return (value or "").strip().upper()


# ── Worker Rate ─────────────────────────────────────────────
class JobWorkerRateSerializer(CompanyCheckedSerializer):
    worker_name = serializers.CharField(source="worker.name", read_only=True)
    worker_code = serializers.CharField(source="worker.worker_code", read_only=True)
    job_type_name = serializers.CharField(source="job_type.name", read_only=True)
    category_name = serializers.CharField(source="job_type.category.name", read_only=True)
    uom_code = serializers.CharField(source="job_type.uom.code", read_only=True)
    is_currently_active = serializers.SerializerMethodField()
    company_checked_fields = ("worker", "job_type")

    class Meta:
        model = JobWorkerRate
        fields = [
            "id", "worker", "worker_name", "worker_code",
            "job_type", "job_type_name", "category_name", "uom_code",
            "rate", "effective_date", "expiry_date", "notes",
            "is_active", "is_currently_active", "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_is_currently_active(self, obj):
        from django.utils import timezone

        if not obj.is_active:
            return False
        today = timezone.now().date()
        if obj.effective_date > today:
            return False
        if obj.expiry_date and obj.expiry_date < today:
            return False
        return True

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("rate") is not None and attrs["rate"] < 0:
            raise serializers.ValidationError({"rate": "Rate cannot be negative."})
        eff = attrs.get("effective_date") or getattr(self.instance, "effective_date", None)
        exp = attrs.get("expiry_date", getattr(self.instance, "expiry_date", None))
        if eff and exp and exp < eff:
            raise serializers.ValidationError(
                {"expiry_date": "Expiry date cannot be before effective date."}
            )
        return attrs


# ── Item Roll Spec ──────────────────────────────────────────
class ItemRollSpecSerializer(CompanyCheckedSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    company_checked_fields = ("product",)

    class Meta:
        model = ItemRollSpec
        fields = [
            "id", "product", "product_name", "product_code",
            "inches_per_roll", "open_end_margin_inches",
            "close_end_margin_inches", "extra_percent", "remarks",
            "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]
        validators = []

    def validate(self, attrs):
        attrs = super().validate(attrs)
        company = self._company()
        product = attrs.get("product")
        if company and product:
            qs = ItemRollSpec.objects.filter(company=company, product=product)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    {"product": "A roll spec already exists for this item."}
                )
        ipr = attrs.get("inches_per_roll")
        if ipr is not None and ipr <= 0:
            raise serializers.ValidationError(
                {"inches_per_roll": "Inches per roll must be greater than zero."}
            )
        return attrs


# ═════════════════════════════════════════════════════════════
#  PHASE 2
# ═════════════════════════════════════════════════════════════
def _user_name(user):
    if not user:
        return None
    return user.get_full_name() or user.username


class JobWorkStageSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    category_code = serializers.CharField(source="category.code", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True, default=None)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    skip_reason_type_display = serializers.CharField(
        source="get_skip_reason_type_display", read_only=True
    )
    completed_by_name = serializers.SerializerMethodField()
    skipped_by_name = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkStage
        fields = [
            "id", "category", "category_name", "category_code", "sequence",
            "status", "status_display",
            "planned_qty", "uom", "uom_code", "completed_qty",
            "due_date", "notes", "started_at",
            "completed_by_name", "completed_at", "completion_remarks",
            "skipped_by_name", "skipped_at",
            "skip_reason_type", "skip_reason_type_display", "skip_reason",
        ]
        read_only_fields = fields

    def get_completed_by_name(self, obj):
        return _user_name(obj.completed_by)

    def get_skipped_by_name(self, obj):
        return _user_name(obj.skipped_by)


class JobWorkLogSerializer(serializers.ModelSerializer):
    performed_by_name = serializers.SerializerMethodField()
    stage_name = serializers.CharField(source="stage.category.name", read_only=True, default=None)

    class Meta:
        model = JobWorkLog
        fields = ["id", "action", "message", "stage", "stage_name",
                  "performed_by_name", "performed_at"]

    def get_performed_by_name(self, obj):
        return _user_name(obj.performed_by)


class JobWorkOrderSerializer(serializers.ModelSerializer):
    sales_order_number = serializers.CharField(source="sales_order.order_number", read_only=True)
    sales_order_status = serializers.CharField(source="sales_order.status", read_only=True)
    customer_name = serializers.CharField(source="sales_order.customer.name", read_only=True)
    customer_po_ref = serializers.CharField(source="sales_order.customer_po_ref", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    delivery_mode_display = serializers.CharField(source="get_delivery_mode_display", read_only=True)
    stages = JobWorkStageSerializer(many=True, read_only=True)
    total_stages = serializers.SerializerMethodField()
    done_stages = serializers.SerializerMethodField()
    current_stage = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    cancelled_by_name = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkOrder
        fields = [
            "id", "order_number",
            "sales_order", "sales_order_number", "sales_order_status",
            "customer_name", "customer_po_ref",
            "sales_order_item", "product", "product_name", "product_code",
            "uom", "uom_code",
            "ordered_qty", "qty_from_stock", "qty_for_job_work",
            "stock_available_at_creation",
            "delivery_mode", "delivery_mode_display",
            "due_date", "status", "status_display", "remarks",
            "stages", "total_stages", "done_stages", "current_stage",
            "created_by_name", "created_at", "updated_at",
            "cancelled_by_name", "cancelled_at", "cancel_reason",
        ]
        read_only_fields = fields

    def _stages(self, obj):
        # uses the prefetch cache when the view has prefetched stages
        return list(obj.stages.all())

    def get_total_stages(self, obj):
        return len([s for s in self._stages(obj) if s.status != "skipped"])

    def get_done_stages(self, obj):
        return len([s for s in self._stages(obj) if s.status == "completed"])

    def get_current_stage(self, obj):
        for s in self._stages(obj):
            if s.status in ("ready", "in_progress"):
                return s.category.name
        return None

    def get_created_by_name(self, obj):
        return _user_name(obj.created_by)

    def get_cancelled_by_name(self, obj):
        return _user_name(obj.cancelled_by)


class JobWorkOrderDetailSerializer(JobWorkOrderSerializer):
    logs = JobWorkLogSerializer(many=True, read_only=True)

    class Meta(JobWorkOrderSerializer.Meta):
        fields = JobWorkOrderSerializer.Meta.fields + ["logs"]
        read_only_fields = fields


# ── input serializers (what the screens send) ───────────────
SKIP_REASON_VALUES = [c[0] for c in JobWorkStage.SKIP_REASON_CHOICES]


class StageInputSerializer(serializers.Serializer):
    category = serializers.IntegerField()
    planned_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    uom = serializers.IntegerField(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=255)
    skip = serializers.BooleanField(required=False, default=False)
    skip_reason_type = serializers.ChoiceField(
        choices=SKIP_REASON_VALUES, required=False, allow_blank=True
    )
    skip_reason = serializers.CharField(required=False, allow_blank=True, max_length=255)


class JobWorkOrderCreateSerializer(serializers.Serializer):
    sales_order_item = serializers.IntegerField()
    qty_from_stock = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, default=0
    )
    qty_for_job_work = serializers.DecimalField(max_digits=15, decimal_places=4)
    delivery_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.DELIVERY_MODE_CHOICES],
        default=JobWorkOrder.DELIVERY_PARTIAL,
    )
    due_date = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)
    stages = StageInputSerializer(many=True, required=False)


class JobWorkOrderUpdateSerializer(serializers.Serializer):
    qty_from_stock = serializers.DecimalField(max_digits=15, decimal_places=4, required=False)
    qty_for_job_work = serializers.DecimalField(max_digits=15, decimal_places=4, required=False)
    delivery_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.DELIVERY_MODE_CHOICES], required=False
    )
    due_date = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class StageUpdateSerializer(serializers.Serializer):
    planned_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    uom = serializers.IntegerField(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=255)


class StageConfirmSerializer(serializers.Serializer):
    completed_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    remarks = serializers.CharField(required=False, allow_blank=True, max_length=255)


class StageSkipSerializer(serializers.Serializer):
    skip_reason_type = serializers.ChoiceField(choices=SKIP_REASON_VALUES)
    skip_reason = serializers.CharField(required=False, allow_blank=True, max_length=255)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255)


class ReleaseReservationsSerializer(serializers.Serializer):
    reservation_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
