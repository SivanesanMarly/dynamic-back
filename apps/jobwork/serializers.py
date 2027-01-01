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
    JobWorkJobSheet, JobWorkBill, JobWorkPayment, JobWorkPaymentTerm,
)


def _op_user_name(user):
    if not user:
        return None
    return user.get_full_name() or user.username


def _can_see_client(serializer, company=None):
    request = serializer.context.get("request")
    if not request or not getattr(request, "user", None):
        return False
    from apps.core.client_access import can_view_client_details

    return can_view_client_details(request.user, getattr(request, "company", None) or company)


class JobWorkAssignmentSerializer(serializers.ModelSerializer):
    worker_name = serializers.CharField(source="worker.name", read_only=True)
    worker_code = serializers.CharField(source="worker.worker_code", read_only=True)
    worker_phone = serializers.CharField(source="worker.phone", read_only=True)
    job_type_name = serializers.CharField(source="job_type.name", read_only=True)
    job_type_code = serializers.CharField(source="job_type.code", read_only=True)
    uom_code = serializers.CharField(source="job_type.uom.code", read_only=True, default="")
    stage_name = serializers.CharField(source="stage.category.name", read_only=True)
    stage_status = serializers.CharField(source="stage.status", read_only=True)
    order_id = serializers.IntegerField(source="stage.job_order_id", read_only=True)
    order_number = serializers.CharField(source="stage.job_order.order_number", read_only=True)
    product_id = serializers.IntegerField(source="stage.job_order.product_id", read_only=True)
    product_name = serializers.CharField(source="stage.job_order.product.name", read_only=True)
    product_code = serializers.CharField(source="stage.job_order.product.product_code", read_only=True)
    order_uom_id = serializers.IntegerField(source="stage.job_order.uom_id", read_only=True)
    order_uom_code = serializers.CharField(source="stage.job_order.uom.code", read_only=True)
    customer_name = serializers.SerializerMethodField()
    job_work_mode = serializers.CharField(source="stage.job_order.job_work_mode", read_only=True)
    order_warehouse = serializers.IntegerField(source="stage.job_order.warehouse_id", read_only=True, default=None)
    order_warehouse_name = serializers.SerializerMethodField()
    order_warehouse_code = serializers.SerializerMethodField()
    order_warehouse_type = serializers.SerializerMethodField()
    is_forced_order = serializers.BooleanField(source="stage.job_order.is_forced_order", read_only=True)
    received_qty = serializers.SerializerMethodField()
    damaged_qty = serializers.SerializerMethodField()
    missing_qty = serializers.SerializerMethodField()
    pending_qty = serializers.SerializerMethodField()
    issues_count = serializers.SerializerMethodField()
    issue_dcs = serializers.SerializerMethodField()
    receipts_count = serializers.SerializerMethodField()
    estimated_cost = serializers.SerializerMethodField()
    can_receive_output = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkAssignment
        fields = [
            "id", "stage", "stage_name", "stage_status",
            "order_id", "order_number", "customer_name", "job_work_mode",
            "order_warehouse", "order_warehouse_name", "order_warehouse_code", "order_warehouse_type",
            "is_forced_order",
            "product_id", "product_name", "product_code",
            "order_uom_id", "order_uom_code",
            "worker", "worker_name", "worker_code", "worker_phone",
            "job_type", "job_type_name", "job_type_code", "uom_code",
            "assigned_qty", "received_qty", "damaged_qty", "missing_qty", "pending_qty",
            "rate", "estimated_cost", "status", "assigned_date", "due_date", "notes",
            "issues_count", "issue_dcs", "receipts_count", "can_receive_output",
            "cancelled_at", "cancel_reason",
            "created_at", "updated_at",
        ]
        read_only_fields = fields

    def get_order_warehouse_name(self, obj):
        wh = obj.stage.job_order.warehouse
        return wh.name if wh else None

    def get_order_warehouse_code(self, obj):
        wh = obj.stage.job_order.warehouse
        return wh.code if wh else None

    def get_order_warehouse_type(self, obj):
        wh = obj.stage.job_order.warehouse
        return wh.warehouse_type if wh else None

    def get_customer_name(self, obj):
        if not _can_see_client(self, obj.stage.job_order.company):
            return ""
        so = obj.stage.job_order.sales_order
        return so.customer.name if so and so.customer_id else "Direct / Force Order"

    def _receipt_sums(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "receipts" in obj._prefetched_objects_cache:
            recs = list(obj.receipts.all())
            return (
                sum((r.good_qty for r in recs), 0),
                sum((r.damaged_qty for r in recs), 0),
                sum((r.missing_qty for r in recs), 0),
            )
        from django.db.models import Sum

        agg = obj.receipts.aggregate(
            g=Sum("good_qty"), d=Sum("damaged_qty"), m=Sum("missing_qty")
        )
        return agg["g"] or 0, agg["d"] or 0, agg["m"] or 0

    def get_received_qty(self, obj):
        return self._receipt_sums(obj)[0]

    def get_damaged_qty(self, obj):
        return self._receipt_sums(obj)[1]

    def get_missing_qty(self, obj):
        return self._receipt_sums(obj)[2]

    def get_pending_qty(self, obj):
        g, d, m = self._receipt_sums(obj)
        rem = obj.assigned_qty - (g + d + m)
        return rem if rem > 0 else 0

    def get_issues_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "issues" in obj._prefetched_objects_cache:
            return len(obj.issues.all())
        return obj.issues.count()

    def get_issue_dcs(self, obj):
        issues = (
            obj.issues.all()
            if (hasattr(obj, "_prefetched_objects_cache") and "issues" in obj._prefetched_objects_cache)
            else obj.issues.order_by("-issue_date", "-id")
        )
        return [
            {
                "id": i.id,
                "issue_number": i.issue_number,
                "issue_date": i.issue_date,
            }
            for i in issues
        ]

    def get_receipts_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "receipts" in obj._prefetched_objects_cache:
            return len(obj.receipts.all())
        return obj.receipts.count()

    def get_estimated_cost(self, obj):
        return obj.assigned_qty * obj.rate

    def get_can_receive_output(self, obj):
        request = self.context.get("request")
        if not request or not getattr(request, "user", None):
            return False
        from .permissions import can_receive_jobwork_output

        return can_receive_jobwork_output(
            request.user, getattr(request, "company", None) or obj.stage.job_order.company, obj.stage.job_order
        )


class JobWorkIssueSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    warehouse_code = serializers.CharField(source="warehouse.code", read_only=True)
    worker_id = serializers.IntegerField(source="assignment.worker_id", read_only=True)
    worker_name = serializers.CharField(source="assignment.worker.name", read_only=True)
    worker_code = serializers.CharField(source="assignment.worker.worker_code", read_only=True)
    worker_phone = serializers.CharField(source="assignment.worker.phone", read_only=True)
    worker_address = serializers.CharField(source="assignment.worker.address", read_only=True)
    worker_city = serializers.CharField(source="assignment.worker.city", read_only=True)
    worker_state = serializers.CharField(source="assignment.worker.state", read_only=True)
    worker_pincode = serializers.CharField(source="assignment.worker.pincode", read_only=True)
    worker_gst = serializers.CharField(source="assignment.worker.gst_number", read_only=True)
    job_type_name = serializers.CharField(source="assignment.job_type.name", read_only=True)
    stage_id = serializers.IntegerField(source="assignment.stage_id", read_only=True)
    stage_name = serializers.CharField(source="assignment.stage.category.name", read_only=True)
    order_id = serializers.IntegerField(source="assignment.stage.job_order_id", read_only=True)
    order_number = serializers.CharField(source="assignment.stage.job_order.order_number", read_only=True)
    sales_order_number = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="assignment.stage.job_order.product.name", read_only=True)
    delivery_challan_number = serializers.CharField(source="delivery_challan.dc_number", read_only=True, default=None)
    posted_by_name = serializers.SerializerMethodField()
    forced_by_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkIssue
        fields = [
            "id", "issue_number", "assignment",
            "order_id", "order_number", "sales_order_number", "product_name",
            "stage_id", "stage_name", "job_type_name",
            "worker_id", "worker_name", "worker_code", "worker_phone",
            "worker_address", "worker_city", "worker_state", "worker_pincode", "worker_gst",
            "warehouse", "warehouse_name", "warehouse_code",
            "issue_date", "expected_return_date", "status",
            "transport_name", "lr_number", "vehicle_number", "driver_name",
            "delivery_challan", "delivery_challan_number",
            "is_forced", "force_reason", "forced_by_name",
            "defer_inventory_update", "inventory_reconciled_at",
            "remarks", "posted_by_name", "posted_at", "lines",
            "created_at",
        ]
        read_only_fields = fields

    def get_sales_order_number(self, obj):
        so = obj.assignment.stage.job_order.sales_order
        return so.order_number if so else None

    def get_posted_by_name(self, obj):
        return _op_user_name(obj.posted_by)

    def get_forced_by_name(self, obj):
        return _op_user_name(obj.forced_by)

    def get_lines(self, obj):
        return [
            {
                "id": line.id,
                "product": line.product_id,
                "product_name": line.product.name,
                "product_code": line.product.product_code,
                "uom": line.uom_id,
                "uom_code": line.uom.code,
                "qty": line.qty,
                "shortage_qty": line.shortage_qty,
                "rolls_issued": line.rolls_issued,
                "pullers_issued": line.pullers_issued,
                "deduction_rate": line.deduction_rate,
            }
            for line in obj.lines.select_related("product", "uom").all()
        ]


class JobWorkStageReceiptSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    output_product_name = serializers.CharField(source="output_product.name", read_only=True)
    output_product_code = serializers.CharField(source="output_product.product_code", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    worker_id = serializers.IntegerField(source="assignment.worker_id", read_only=True)
    worker_name = serializers.CharField(source="assignment.worker.name", read_only=True)
    worker_code = serializers.CharField(source="assignment.worker.worker_code", read_only=True)
    job_type_name = serializers.CharField(source="assignment.job_type.name", read_only=True)
    rate = serializers.DecimalField(source="assignment.rate", max_digits=15, decimal_places=4, read_only=True)
    stage_id = serializers.IntegerField(source="assignment.stage_id", read_only=True)
    stage_name = serializers.CharField(source="assignment.stage.category.name", read_only=True)
    order_id = serializers.IntegerField(source="assignment.stage.job_order_id", read_only=True)
    order_number = serializers.CharField(source="assignment.stage.job_order.order_number", read_only=True)
    received_by_name = serializers.SerializerMethodField()
    yield_percent = serializers.SerializerMethodField()
    gross_value = serializers.SerializerMethodField()
    shortage_deduction = serializers.SerializerMethodField()
    net_billable_value = serializers.SerializerMethodField()
    is_billed = serializers.SerializerMethodField()
    bill_number = serializers.SerializerMethodField()
    damage_photo_url = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkStageReceipt
        fields = [
            "id", "receipt_number", "split_number", "assignment",
            "order_id", "order_number", "stage_id", "stage_name",
            "worker_id", "worker_name", "worker_code", "job_type_name", "rate",
            "warehouse", "warehouse_name",
            "output_product", "output_product_name", "output_product_code",
            "uom", "uom_code",
            "receipt_date", "good_qty", "damaged_qty", "missing_qty", "waste_qty", "rejected_qty",
            "damage_deduction_rate", "missing_deduction_rate", "damage_notes",
            "damage_report", "damage_photo", "damage_photo_url",
            "yield_percent", "rolls_used", "pullers_used",
            "gross_value", "shortage_deduction", "net_billable_value", "is_billed", "bill_number",
            "remarks", "received_by_name", "created_at",
        ]
        read_only_fields = fields

    def get_damage_photo_url(self, obj):
        if not obj.damage_photo:
            return None
        request = self.context.get("request")
        try:
            url = obj.damage_photo.url
        except Exception:
            return None
        return request.build_absolute_uri(url) if request else url

    def get_received_by_name(self, obj):
        return _op_user_name(obj.received_by)

    def get_yield_percent(self, obj):
        total = obj.good_qty + obj.damaged_qty + obj.missing_qty + obj.waste_qty + obj.rejected_qty
        if not total:
            return 100.0
        return round(float((obj.good_qty / total) * 100), 2)

    def get_gross_value(self, obj):
        return obj.good_qty * obj.assignment.rate

    def get_shortage_deduction(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "shortages" in obj._prefetched_objects_cache:
            return sum((s.deduction_amount for s in obj.shortages.all() if not s.is_waived), 0)
        from django.db.models import Sum
        return obj.shortages.filter(is_waived=False).aggregate(total=Sum("deduction_amount"))["total"] or 0

    def get_net_billable_value(self, obj):
        gross = self.get_gross_value(obj)
        ded = self.get_shortage_deduction(obj)
        return max(0, gross - ded)

    def _active_bill_line(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "bill_lines" in obj._prefetched_objects_cache:
            for bl in obj.bill_lines.all():
                if bl.bill.status != "cancelled":
                    return bl
            return None
        return obj.bill_lines.select_related("bill").exclude(bill__status="cancelled").first()

    def get_is_billed(self, obj):
        return self._active_bill_line(obj) is not None

    def get_bill_number(self, obj):
        bl = self._active_bill_line(obj)
        return bl.bill.bill_number if bl else None


class JobWorkShortageSerializer(serializers.ModelSerializer):
    worker_id = serializers.IntegerField(source="assignment.worker_id", read_only=True)
    worker_name = serializers.CharField(source="assignment.worker.name", read_only=True)
    stage_name = serializers.CharField(source="assignment.stage.category.name", read_only=True)
    order_id = serializers.IntegerField(source="assignment.stage.job_order_id", read_only=True)
    order_number = serializers.CharField(source="assignment.stage.job_order.order_number", read_only=True)
    receipt_number = serializers.CharField(source="receipt.receipt_number", read_only=True, default=None)
    waived_by_name = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkShortage
        fields = [
            "id", "assignment", "receipt", "receipt_number", "shortage_date",
            "order_id", "order_number", "stage_name",
            "worker_id", "worker_name",
            "material_name", "issued_qty", "used_qty", "shortage_qty",
            "deduction_rate", "deduction_amount",
            "is_waived", "waive_reason", "waived_by_name", "waived_at",
        ]
        read_only_fields = fields

    def get_waived_by_name(self, obj):
        return _op_user_name(obj.waived_by)


class JobWorkJobSheetSerializer(serializers.ModelSerializer):
    bom_code = serializers.CharField(source="bom.bom_code", read_only=True, default=None)
    stage_name = serializers.CharField(source="stage.category.name", read_only=True)
    stage_planned_qty = serializers.DecimalField(
        source="stage.planned_qty", max_digits=15, decimal_places=4, read_only=True
    )
    stage_uom_code = serializers.CharField(source="stage.uom.code", read_only=True, default="")
    order_id = serializers.IntegerField(source="stage.job_order_id", read_only=True)
    order_number = serializers.CharField(source="stage.job_order.order_number", read_only=True)
    sales_order_number = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="stage.job_order.product.name", read_only=True)
    product_code = serializers.CharField(source="stage.job_order.product.product_code", read_only=True)
    zip_end_type_display = serializers.CharField(source="get_zip_end_type_display", read_only=True)
    generated_by_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkJobSheet
        fields = [
            "id", "stage", "stage_name", "stage_planned_qty", "stage_uom_code",
            "order_id", "order_number", "sales_order_number", "customer_name",
            "product_name", "product_code",
            "bom", "bom_code", "sheet_date",
            "zip_end_type", "zip_end_type_display", "margin_inches",
            "cut_length_inches", "total_inches", "inches_per_roll",
            "rolls_required", "extra_percent", "rolls_with_extra",
            "generated_by", "generated_by_name", "generated_at", "lines",
        ]
        read_only_fields = fields

    def get_sales_order_number(self, obj):
        so = obj.stage.job_order.sales_order
        return so.order_number if so else None

    def get_customer_name(self, obj):
        if not _can_see_client(self, obj.stage.job_order.company):
            return ""
        so = obj.stage.job_order.sales_order
        return so.customer.name if so and so.customer_id else "Direct / Force Order"

    def get_generated_by_name(self, obj):
        return _op_user_name(obj.generated_by)

    def get_lines(self, obj):
        return [
            {
                "id": x.id,
                "product": x.product_id,
                "product_name": x.product.name,
                "product_code": x.product.product_code,
                "uom": x.uom,
                "qty_per_unit": x.qty_per_unit,
                "required_qty": x.required_qty,
            }
            for x in obj.lines.select_related("product").all()
        ]


class JobWorkPaymentTermSerializer(serializers.ModelSerializer):
    worker_name = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    balance_amount = serializers.DecimalField(max_digits=15, decimal_places=4, read_only=True)

    class Meta:
        model = JobWorkPaymentTerm
        fields = [
            "id", "job_order", "worker", "worker_name",
            "sequence", "term_label", "percentage",
            "planned_amount", "paid_amount", "balance_amount",
            "due_date", "status", "status_display", "notes",
        ]
        read_only_fields = fields

    def get_worker_name(self, obj):
        return obj.worker.name if obj.worker_id else None


class JobWorkPaymentSerializer(serializers.ModelSerializer):
    order_number = serializers.SerializerMethodField()
    bill_number = serializers.SerializerMethodField()
    worker_name = serializers.SerializerMethodField()
    worker_code = serializers.SerializerMethodField()
    payment_type_display = serializers.CharField(source="get_payment_type_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    total_settled = serializers.DecimalField(max_digits=15, decimal_places=4, read_only=True)
    recorded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkPayment
        fields = [
            "id", "payment_number",
            "job_order", "order_number",
            "bill", "bill_number",
            "payment_term",
            "worker", "worker_name", "worker_code",
            "payment_type", "payment_type_display", "term_label",
            "payment_date", "amount", "tds_amount", "total_settled",
            "payment_mode", "payment_reference",
            "status", "status_display", "cancel_reason",
            "remarks", "recorded_by_name", "created_at",
        ]
        read_only_fields = fields

    def get_order_number(self, obj):
        return obj.job_order.order_number if obj.job_order_id else None

    def get_bill_number(self, obj):
        return obj.bill.bill_number if obj.bill_id else None

    def get_worker_name(self, obj):
        return obj.worker.name if obj.worker_id else None

    def get_worker_code(self, obj):
        return obj.worker.worker_code if obj.worker_id else None

    def get_recorded_by_name(self, obj):
        return _op_user_name(obj.recorded_by)


class JobWorkBillSerializer(serializers.ModelSerializer):
    worker_name = serializers.CharField(source="worker.name", read_only=True)
    worker_code = serializers.CharField(source="worker.worker_code", read_only=True)
    worker_phone = serializers.CharField(source="worker.phone", read_only=True)
    worker_address = serializers.CharField(source="worker.address", read_only=True)
    worker_city = serializers.CharField(source="worker.city", read_only=True)
    worker_state = serializers.CharField(source="worker.state", read_only=True)
    worker_gst = serializers.CharField(source="worker.gst_number", read_only=True)
    worker_pan = serializers.CharField(source="worker.pan_number", read_only=True)
    worker_bank_name = serializers.CharField(source="worker.bank_name", read_only=True)
    worker_bank_account = serializers.CharField(source="worker.bank_account_number", read_only=True)
    worker_bank_ifsc = serializers.CharField(source="worker.bank_ifsc", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    balance_amount = serializers.DecimalField(max_digits=15, decimal_places=4, read_only=True)
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    paid_by_name = serializers.SerializerMethodField()
    payments_count = serializers.SerializerMethodField()
    payments = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkBill
        fields = [
            "id", "bill_number", "worker",
            "worker_name", "worker_code", "worker_phone",
            "worker_address", "worker_city", "worker_state",
            "worker_gst", "worker_pan",
            "worker_bank_name", "worker_bank_account", "worker_bank_ifsc",
            "bill_date", "gross_amount", "deduction_amount",
            "gst_percent", "gst_amount", "tds_percent", "tds_amount",
            "payable_amount", "paid_amount", "balance_amount",
            "status", "status_display",
            "approved_by_name", "approved_at",
            "paid_by_name", "paid_at", "payment_mode", "payment_reference",
            "payments_count", "payments",
            "cancel_reason", "remarks", "created_by_name", "created_at", "lines",
        ]
        read_only_fields = fields

    def get_created_by_name(self, obj):
        return _op_user_name(obj.created_by)

    def get_approved_by_name(self, obj):
        return _op_user_name(obj.approved_by)

    def get_paid_by_name(self, obj):
        return _op_user_name(obj.paid_by)

    def get_payments_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "payments" in obj._prefetched_objects_cache:
            return sum(1 for p in obj.payments.all() if p.status == JobWorkPayment.STATUS_POSTED)
        return obj.payments.filter(status=JobWorkPayment.STATUS_POSTED).count()

    def get_payments(self, obj):
        qs = (
            obj.payments.all()
            if (hasattr(obj, "_prefetched_objects_cache") and "payments" in obj._prefetched_objects_cache)
            else obj.payments.select_related("recorded_by", "job_order", "worker").all()
        )
        return [
            {
                "id": p.id,
                "payment_number": p.payment_number,
                "payment_type": p.payment_type,
                "payment_type_display": p.get_payment_type_display(),
                "term_label": p.term_label,
                "payment_date": p.payment_date,
                "amount": p.amount,
                "tds_amount": p.tds_amount,
                "total_settled": p.total_settled,
                "payment_mode": p.payment_mode,
                "payment_reference": p.payment_reference,
                "status": p.status,
                "remarks": p.remarks,
                "recorded_by_name": _op_user_name(p.recorded_by),
            }
            for p in qs
        ]

    def get_lines(self, obj):
        return [
            {
                "id": x.id,
                "assignment": x.assignment_id,
                "receipt": x.receipt_id,
                "receipt_number": x.receipt.receipt_number,
                "receipt_date": x.receipt.receipt_date,
                "order_number": x.assignment.stage.job_order.order_number,
                "stage_name": x.assignment.stage.category.name,
                "job_type_name": x.assignment.job_type.name,
                "output_product_name": x.receipt.output_product.name,
                "uom_code": x.receipt.uom.code,
                "qty": x.qty,
                "damaged_qty": x.receipt.damaged_qty,
                "missing_qty": x.receipt.missing_qty,
                "damage_notes": x.receipt.damage_notes,
                "rate": x.rate,
                "amount": x.amount,
                "deduction": x.deduction,
                "net": x.amount - x.deduction,
            }
            for x in obj.lines.select_related(
                "receipt__output_product",
                "receipt__uom",
                "assignment__job_type",
                "assignment__stage__category",
                "assignment__stage__job_order",
            ).all()
        ]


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
    warehouse_code = serializers.CharField(source="warehouse.code", read_only=True, default=None)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default=None)
    company_checked_fields = ("categories",)

    class Meta:
        model = JobWorker
        fields = [
            "id", "worker_code", "name", "contact_person",
            "phone", "alternate_phone", "email",
            "address", "city", "state", "pincode",
            "gst_number", "pan_number",
            "bank_name", "bank_account_number", "bank_ifsc",
            "warehouse", "warehouse_code", "warehouse_name",
            "categories", "category_names", "remarks",
            "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["worker_code", "warehouse_code", "warehouse_name", "created_at", "updated_at"]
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
    assigned_total = serializers.SerializerMethodField()
    received_total = serializers.SerializerMethodField()
    available_from_prev_stage = serializers.SerializerMethodField()
    ready_to_start_qty = serializers.SerializerMethodField()
    prev_stage_name = serializers.SerializerMethodField()
    has_job_sheet = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkStage
        fields = [
            "id", "category", "category_name", "category_code", "sequence",
            "status", "status_display",
            "planned_qty", "uom", "uom_code", "completed_qty",
            "assigned_total", "received_total",
            "available_from_prev_stage", "ready_to_start_qty", "prev_stage_name",
            "has_job_sheet",
            "start_date", "due_date", "notes", "started_at",
            "completed_by_name", "completed_at", "completion_remarks",
            "skipped_by_name", "skipped_at",
            "skip_reason_type", "skip_reason_type_display", "skip_reason",
        ]
        read_only_fields = fields

    def get_completed_by_name(self, obj):
        return _user_name(obj.completed_by)

    def get_skipped_by_name(self, obj):
        return _user_name(obj.skipped_by)

    def _active_assignments(self, obj):
        return [a for a in obj.assignments.all() if a.status != "cancelled"]

    def get_assigned_total(self, obj):
        return sum((a.assigned_qty for a in self._active_assignments(obj)), 0)

    def get_received_total(self, obj):
        total = 0
        for a in self._active_assignments(obj):
            if hasattr(a, "_prefetched_objects_cache") and "receipts" in a._prefetched_objects_cache:
                total += sum((r.good_qty for r in a.receipts.all()), 0)
            else:
                from django.db.models import Sum
                total += a.receipts.aggregate(t=Sum("good_qty"))["t"] or 0
        return total

    def get_available_from_prev_stage(self, obj):
        from .services.job_order import stage_available_from_prev
        return float(stage_available_from_prev(obj))

    def get_ready_to_start_qty(self, obj):
        from .services.job_order import stage_available_from_prev
        avail = float(stage_available_from_prev(obj))
        assigned = float(self.get_assigned_total(obj) or 0)
        return max(0.0, round(avail - assigned, 4))

    def get_prev_stage_name(self, obj):
        from .services.job_order import prev_active_stage
        prev = prev_active_stage(obj)
        return prev.category.name if prev else None

    def get_has_job_sheet(self, obj):
        try:
            return obj.job_sheet is not None
        except JobWorkJobSheet.DoesNotExist:
            return False


class JobWorkStageDetailSerializer(JobWorkStageSerializer):
    assignments = JobWorkAssignmentSerializer(many=True, read_only=True)
    job_sheet = serializers.SerializerMethodField()

    class Meta(JobWorkStageSerializer.Meta):
        fields = JobWorkStageSerializer.Meta.fields + ["assignments", "job_sheet"]
        read_only_fields = fields

    def get_job_sheet(self, obj):
        try:
            sheet = obj.job_sheet
        except JobWorkJobSheet.DoesNotExist:
            return None
        return JobWorkJobSheetSerializer(sheet, context=self.context).data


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
    sales_order_number = serializers.SerializerMethodField()
    sales_order_status = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    customer_po_ref = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    job_work_mode_display = serializers.CharField(source="get_job_work_mode_display", read_only=True)
    warehouse_name = serializers.SerializerMethodField()
    warehouse_code = serializers.SerializerMethodField()
    warehouse_location = serializers.SerializerMethodField()
    warehouse_address = serializers.SerializerMethodField()
    warehouse_phone = serializers.SerializerMethodField()
    warehouse_contact_person = serializers.SerializerMethodField()
    warehouse_type = serializers.SerializerMethodField()
    warehouse_type_display = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    assigned_workers_detail = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    delivery_mode_display = serializers.CharField(source="get_delivery_mode_display", read_only=True)
    warehouse_status_display = serializers.CharField(source="get_warehouse_status_display", read_only=True)
    manager_status_display = serializers.CharField(source="get_manager_status_display", read_only=True)
    stages = JobWorkStageSerializer(many=True, read_only=True)
    total_stages = serializers.SerializerMethodField()
    done_stages = serializers.SerializerMethodField()
    current_stage = serializers.SerializerMethodField()
    assigned_members = serializers.SerializerMethodField()
    assigned_members_detail = serializers.SerializerMethodField()
    warehouse_members = serializers.SerializerMethodField()
    warehouse_members_detail = serializers.SerializerMethodField()
    manager_members = serializers.SerializerMethodField()
    manager_members_detail = serializers.SerializerMethodField()
    my_allocation_roles = serializers.SerializerMethodField()
    warehouse_updated_by_name = serializers.SerializerMethodField()
    manager_updated_by_name = serializers.SerializerMethodField()
    forced_by_name = serializers.SerializerMethodField()
    migrated_from_order_number = serializers.SerializerMethodField()
    migrated_from_mode_display = serializers.SerializerMethodField()
    migrated_by_name = serializers.SerializerMethodField()
    migrated_orders = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    cancelled_by_name = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkOrder
        fields = [
            "id", "order_number",
            "job_work_mode", "job_work_mode_display",
            "warehouse", "warehouse_name", "warehouse_code", "warehouse_location",
            "warehouse_address", "warehouse_phone", "warehouse_contact_person",
            "warehouse_type", "warehouse_type_display",
            "department", "department_name",
            "assigned_workers_detail",
            "sales_order", "sales_order_number", "sales_order_status",
            "customer_name", "customer_po_ref",
            "sales_order_item", "product", "product_name", "product_code",
            "uom", "uom_code",
            "ordered_qty", "qty_from_stock", "qty_for_job_work",
            "stock_available_at_creation",
            "delivery_mode", "delivery_mode_display",
            "order_date", "due_date", "status", "status_display", "remarks",
            "assigned_members", "assigned_members_detail",
            "warehouse_members", "warehouse_members_detail",
            "manager_members", "manager_members_detail",
            "warehouse_status", "warehouse_status_display", "warehouse_status_note",
            "warehouse_updated_by_name", "warehouse_updated_at",
            "manager_status", "manager_status_display", "manager_status_note",
            "manager_updated_by_name", "manager_updated_at",
            "is_forced_order", "force_reason", "forced_by_name", "forced_at",
            "is_highlighted", "highlight_note",
            "migrated_from_order", "migrated_from_order_number",
            "migrated_from_mode", "migrated_from_mode_display",
            "migrated_at", "migrated_by_name", "migration_reason",
            "migrated_orders",
            "my_allocation_roles",
            "stages", "total_stages", "done_stages", "current_stage",
            "created_by_name", "created_at", "updated_at",
            "cancelled_by_name", "cancelled_at", "cancel_reason",
        ]
        read_only_fields = fields

    def get_warehouse_name(self, obj):
        return obj.warehouse.name if obj.warehouse_id else None

    def get_warehouse_code(self, obj):
        return obj.warehouse.code if obj.warehouse_id else None

    def get_warehouse_location(self, obj):
        return obj.warehouse.location if obj.warehouse_id else ""

    def get_warehouse_address(self, obj):
        if not obj.warehouse_id:
            return ""
        return obj.warehouse.address or obj.warehouse.location or ""

    def get_warehouse_phone(self, obj):
        return obj.warehouse.phone if obj.warehouse_id else ""

    def get_warehouse_contact_person(self, obj):
        return obj.warehouse.contact_person if obj.warehouse_id else ""

    def get_warehouse_type(self, obj):
        return obj.warehouse.warehouse_type if obj.warehouse_id else None

    def get_warehouse_type_display(self, obj):
        return obj.warehouse.get_warehouse_type_display() if obj.warehouse_id else None

    def get_department_name(self, obj):
        return obj.department.name if obj.department_id else None

    def get_assigned_workers_detail(self, obj):
        rows = []
        seen_assignments = set()
        for stage in self._stages(obj):
            if hasattr(stage, "_prefetched_objects_cache") and "assignments" in stage._prefetched_objects_cache:
                assigns = stage.assignments.all()
            else:
                assigns = stage.assignments.select_related("worker", "job_type").all()
            for a in assigns:
                if a.status == "cancelled" or a.id in seen_assignments:
                    continue
                seen_assignments.add(a.id)
                w = a.worker
                rows.append(
                    {
                        "assignment_id": a.id,
                        "worker_id": w.id,
                        "worker_code": w.worker_code,
                        "name": w.name,
                        "contact_person": w.contact_person or "",
                        "phone": w.phone or "",
                        "address": w.address or "",
                        "city": w.city or "",
                        "gst_number": w.gst_number or "",
                        "stage_name": stage.category.name,
                        "job_type_name": a.job_type.name if a.job_type_id else "",
                        "assigned_qty": float(a.assigned_qty or 0),
                        "rate": float(a.rate or 0),
                        "estimated_cost": float((a.assigned_qty or 0) * (a.rate or 0)),
                        "status": a.status,
                    }
                )
        return rows

    def get_sales_order_number(self, obj):
        return obj.sales_order.order_number if obj.sales_order_id else None

    def get_sales_order_status(self, obj):
        return obj.sales_order.status if obj.sales_order_id else None

    def get_customer_name(self, obj):
        if not _can_see_client(self, obj.company):
            return ""
        if obj.sales_order_id and obj.sales_order.customer_id:
            return obj.sales_order.customer.name
        return "Direct / Force Order"

    def get_customer_po_ref(self, obj):
        if not _can_see_client(self, obj.company):
            return ""
        return obj.sales_order.customer_po_ref if obj.sales_order_id else ""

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

    def _serialize_users(self, users):
        return [
            {
                "id": u.id,
                "username": u.username,
                "name": u.get_full_name() or u.username,
                "email": u.email,
            }
            for u in users
        ]

    def get_assigned_members(self, obj):
        return [u.id for u in obj.assigned_members.all()]

    def get_assigned_members_detail(self, obj):
        return self._serialize_users(obj.assigned_members.all())

    def get_warehouse_members(self, obj):
        return [u.id for u in obj.warehouse_members.all()]

    def get_warehouse_members_detail(self, obj):
        return self._serialize_users(obj.warehouse_members.all())

    def get_manager_members(self, obj):
        return [u.id for u in obj.manager_members.all()]

    def get_manager_members_detail(self, obj):
        return self._serialize_users(obj.manager_members.all())

    def get_my_allocation_roles(self, obj):
        request = self.context.get("request")
        if not request or not getattr(request, "user", None) or not request.user.is_authenticated:
            return []
        from .permissions import is_company_admin

        user = request.user
        roles = []
        if is_company_admin(user, getattr(request, "company", None) or obj.company):
            roles.append("admin")
        if any(u.id == user.id for u in obj.warehouse_members.all()):
            roles.append("warehouse")
        if any(u.id == user.id for u in obj.manager_members.all()):
            roles.append("manager")
        if not roles and any(u.id == user.id for u in obj.assigned_members.all()):
            roles.append("member")
        return roles

    def get_warehouse_updated_by_name(self, obj):
        return _user_name(obj.warehouse_updated_by)

    def get_manager_updated_by_name(self, obj):
        return _user_name(obj.manager_updated_by)

    def get_forced_by_name(self, obj):
        return _user_name(obj.forced_by)

    def get_migrated_from_order_number(self, obj):
        return obj.migrated_from_order.order_number if obj.migrated_from_order_id else None

    def get_migrated_from_mode_display(self, obj):
        return obj.get_migrated_from_mode_display() if obj.migrated_from_mode else None

    def get_migrated_by_name(self, obj):
        return _user_name(obj.migrated_by)

    def get_migrated_orders(self, obj):
        return [
            {
                "id": child.id,
                "order_number": child.order_number,
                "job_work_mode": child.job_work_mode,
                "job_work_mode_display": child.get_job_work_mode_display(),
                "qty_for_job_work": child.qty_for_job_work,
                "uom_code": child.uom.code,
                "status": child.status,
                "status_display": child.get_status_display(),
            }
            for child in obj.migrated_orders.all()
            if not child.is_deleted
        ]

    def get_created_by_name(self, obj):
        return _user_name(obj.created_by)

    def get_cancelled_by_name(self, obj):
        return _user_name(obj.cancelled_by)


class JobWorkOrderDetailSerializer(JobWorkOrderSerializer):
    stages = JobWorkStageDetailSerializer(many=True, read_only=True)
    logs = JobWorkLogSerializer(many=True, read_only=True)
    delivery_challans = serializers.SerializerMethodField()

    class Meta(JobWorkOrderSerializer.Meta):
        fields = JobWorkOrderSerializer.Meta.fields + ["logs", "delivery_challans"]
        read_only_fields = fields

    def get_delivery_challans(self, obj):
        challans = obj.delivery_challans.filter(is_deleted=False).select_related(
            "supplier", "warehouse", "job_work_assignment__worker"
        ).order_by("-dc_date", "-id")
        return [
            {
                "id": c.id,
                "dc_number": c.dc_number,
                "dc_date": c.dc_date,
                "status": c.status,
                "supplier_name": c.supplier.name,
                "warehouse_name": c.warehouse.name,
                "assignment": c.job_work_assignment_id,
                "worker_name": c.job_work_assignment.worker.name if c.job_work_assignment_id else None,
            }
            for c in challans
        ]


# ── input serializers (what the screens send) ───────────────
SKIP_REASON_VALUES = [c[0] for c in JobWorkStage.SKIP_REASON_CHOICES]


class StageInputSerializer(serializers.Serializer):
    category = serializers.IntegerField()
    planned_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    uom = serializers.IntegerField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=255)
    skip = serializers.BooleanField(required=False, default=False)
    skip_reason_type = serializers.ChoiceField(
        choices=SKIP_REASON_VALUES, required=False, allow_blank=True
    )
    skip_reason = serializers.CharField(required=False, allow_blank=True, max_length=255)


class JobWorkOrderCreateSerializer(serializers.Serializer):
    job_work_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.JOB_WORK_MODE_CHOICES],
        required=False,
        default=JobWorkOrder.MODE_EXTERNAL,
    )
    warehouse = serializers.IntegerField(required=False, allow_null=True)
    department = serializers.IntegerField(required=False, allow_null=True)
    sales_order_item = serializers.IntegerField(required=False, allow_null=True)
    product = serializers.IntegerField(required=False, allow_null=True)
    uom = serializers.IntegerField(required=False, allow_null=True)
    qty_from_stock = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, default=0
    )
    qty_for_job_work = serializers.DecimalField(max_digits=15, decimal_places=4)
    delivery_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.DELIVERY_MODE_CHOICES],
        default=JobWorkOrder.DELIVERY_PARTIAL,
    )
    order_date = serializers.DateField(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)
    assigned_members = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
    warehouse_members = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
    manager_members = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
    initial_worker = serializers.IntegerField(required=False, allow_null=True)
    initial_job_type = serializers.IntegerField(required=False, allow_null=True)
    initial_rate = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    initial_assignment_notes = serializers.CharField(
        required=False, allow_blank=True, max_length=255
    )
    force_order = serializers.BooleanField(required=False, default=False)
    force_reason = serializers.CharField(required=False, allow_blank=True, max_length=255)
    stages = StageInputSerializer(many=True, required=False)


class JobWorkOrderUpdateSerializer(serializers.Serializer):
    warehouse = serializers.IntegerField(required=False, allow_null=True)
    qty_from_stock = serializers.DecimalField(max_digits=15, decimal_places=4, required=False)
    qty_for_job_work = serializers.DecimalField(max_digits=15, decimal_places=4, required=False)
    delivery_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.DELIVERY_MODE_CHOICES], required=False
    )
    order_date = serializers.DateField(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class AllocateMembersSerializer(serializers.Serializer):
    member_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
    warehouse_member_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )
    manager_member_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False
    )


class OrderRoleStatusUpdateSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=["warehouse", "manager"], required=False, allow_blank=True)
    status = serializers.CharField(max_length=30)
    note = serializers.CharField(required=False, allow_blank=True, max_length=255)


class StageUpdateSerializer(serializers.Serializer):
    planned_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    uom = serializers.IntegerField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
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


class MigrateJobWorkModeSerializer(serializers.Serializer):
    target_mode = serializers.ChoiceField(
        choices=[c[0] for c in JobWorkOrder.JOB_WORK_MODE_CHOICES]
    )
    migration_type = serializers.ChoiceField(
        choices=["switch", "split"], required=False, default="switch"
    )
    migrate_qty = serializers.DecimalField(
        max_digits=15, decimal_places=4, required=False, allow_null=True
    )
    warehouse = serializers.IntegerField(required=False, allow_null=True)
    department = serializers.IntegerField(required=False, allow_null=True)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255)

