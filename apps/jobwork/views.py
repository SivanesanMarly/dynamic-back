from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status as http
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.companies.views import CompanyScopedAPIView, CompanyScopedViewSet
from apps.users.models import Permission
from apps.core.mixins import SoftDeleteMixin
from apps.sales.models import SalesOrder

from .models import (
    ItemRollSpec,
    JobWorker,
    JobWorkCategory,
    JobWorkerRate,
    JobWorkOrder,
    JobWorkStage,
    JobWorkType,
    JobWorkAssignment, JobWorkBill, JobWorkIssue, JobWorkJobSheet,
    JobWorkPayment, JobWorkPaymentTerm,
    JobWorkShortage, JobWorkStageReceipt,
)
from .permissions import (
    ALL_PERMISSIONS,
    MASTER_PERMISSION_MAP,
    PERM_ORDER_CREATE,
    PERM_ORDER_EDIT,
    PERM_RESERVATION,
    PERM_STAGE_CONFIRM,
    PERM_VIEW,
    JobWorkPermission,
    can_view_client_details,
    get_user_allocation_roles,
    has_accounts_access,
    has_jobwork_permission,
    is_company_admin,
)
from .serializers import (
    AllocateMembersSerializer,
    ItemRollSpecSerializer,
    JobWorkCategorySerializer,
    JobWorkerRateSerializer,
    JobWorkerSerializer,
    JobWorkOrderCreateSerializer,
    JobWorkOrderDetailSerializer,
    JobWorkOrderSerializer,
    JobWorkOrderUpdateSerializer,
    JobWorkTypeSerializer,
    MigrateJobWorkModeSerializer,
    OrderRoleStatusUpdateSerializer,
    ReasonSerializer,
    ReleaseReservationsSerializer,
    StageConfirmSerializer,
    StageSkipSerializer,
    StageUpdateSerializer,
    JobWorkAssignmentSerializer, JobWorkIssueSerializer, JobWorkStageReceiptSerializer,
    JobWorkShortageSerializer, JobWorkJobSheetSerializer, JobWorkBillSerializer,
    JobWorkPaymentSerializer, JobWorkPaymentTermSerializer,
)
from .services import job_order as svc
from .services.setup import run_setup
from .services import stock_check
from .services import operations


def _allowed_order_ids(company, user):
    """
    Super admins, company admins, and Accounts users see all job work orders in the company.
    Regular members (Warehouse / Managers) ONLY see job work orders allocated to them.
    """
    if is_company_admin(user, company) or has_accounts_access(user, company):
        return None
    return list(
        JobWorkOrder.objects.filter(company=company)
        .filter(Q(assigned_members=user) | Q(warehouse_members=user) | Q(manager_members=user))
        .values_list("id", flat=True)
        .distinct()
    )


class JobWorkBaseViewSet(SoftDeleteMixin, CompanyScopedViewSet):
    """Common behaviour: company scoped, soft delete, audit fields, permissions, date range filter."""

    permission_classes = [JobWorkPermission]
    permission_map = MASTER_PERMISSION_MAP
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    date_filter_field = "created_at__date"

    def get_queryset(self):
        qs = super().get_queryset()
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == "true")
        if self.date_filter_field:
            date_from = self.request.query_params.get("date_from")
            date_to = self.request.query_params.get("date_to")
            if date_from:
                qs = qs.filter(**{f"{self.date_filter_field}__gte": date_from})
            if date_to:
                qs = qs.filter(**{f"{self.date_filter_field}__lte": date_to})
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)


# ═════════════════════ PHASE 1 – masters ═════════════════════
class JobWorkCategoryViewSet(JobWorkBaseViewSet):
    queryset = JobWorkCategory.objects.all()
    serializer_class = JobWorkCategorySerializer
    search_fields = ["name", "code"]
    ordering_fields = ["sequence", "name"]

    def perform_destroy(self, instance):
        if instance.types.exists():
            raise DRFValidationError(
                "This category has job work types. Remove or move them first."
            )
        if instance.stages.exists():
            raise DRFValidationError(
                "This category is used in job work orders and cannot be deleted. "
                "Mark it inactive instead."
            )
        super().perform_destroy(instance)


class JobWorkTypeViewSet(JobWorkBaseViewSet):
    queryset = JobWorkType.objects.select_related("category", "uom").all()
    serializer_class = JobWorkTypeSerializer
    filterset_fields = ["category"]
    search_fields = ["name", "code", "category__name"]
    ordering_fields = ["name", "code", "default_rate", "category__sequence"]


class JobWorkerViewSet(JobWorkBaseViewSet):
    queryset = JobWorker.objects.prefetch_related("categories").all()
    serializer_class = JobWorkerSerializer
    filterset_fields = ["categories"]
    search_fields = ["name", "worker_code", "phone", "contact_person", "gst_number", "city"]
    ordering_fields = ["name", "worker_code", "created_at"]

    @transaction.atomic
    def perform_create(self, serializer):
        super().perform_create(serializer)


class JobWorkerRateViewSet(JobWorkBaseViewSet):
    queryset = JobWorkerRate.objects.select_related(
        "worker", "job_type", "job_type__category", "job_type__uom"
    ).all()
    serializer_class = JobWorkerRateSerializer
    date_filter_field = "effective_date"
    filterset_fields = ["worker", "job_type", "job_type__category"]
    search_fields = ["worker__name", "worker__worker_code", "job_type__name"]
    ordering_fields = ["worker__name", "job_type__name", "effective_date", "rate"]

    @action(detail=False, methods=["get"], url_path="current")
    def current(self, request):
        """
        GET /rates/current/?worker=1&job_type=2
        Returns the rate to use today.  Falls back to the job type's
        default rate when the worker has no special rate.
        """
        worker_id = request.query_params.get("worker")
        type_id = request.query_params.get("job_type")
        if not worker_id or not type_id:
            raise DRFValidationError("worker and job_type are required.")

        today = timezone.now().date()
        rate = (
            self.get_queryset()
            .filter(worker_id=worker_id, job_type_id=type_id, is_active=True,
                    effective_date__lte=today)
            .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=today))
            .order_by("-effective_date")
            .first()
        )
        if rate:
            return Response({"rate": rate.rate, "source": "worker_rate", "rate_id": rate.id})

        job_type = JobWorkType.objects.filter(
            company=self.get_company(), pk=type_id
        ).first()
        if not job_type:
            raise DRFValidationError("Job type not found.")
        return Response({"rate": job_type.default_rate, "source": "default_rate", "rate_id": None})


class ItemRollSpecViewSet(JobWorkBaseViewSet):
    queryset = ItemRollSpec.objects.select_related("product").all()
    serializer_class = ItemRollSpecSerializer
    filterset_fields = ["product"]
    search_fields = ["product__name", "product__product_code"]
    ordering_fields = ["product__name", "inches_per_roll"]


# ═════════════════════ PHASE 2 – job work orders ═════════════════════
def _parse_ids(raw):
    """'1,2,3' -> [1, 2, 3]   (empty / None -> None = all warehouses)"""
    if not raw:
        return None
    try:
        return [int(x) for x in str(raw).split(",") if x.strip()]
    except ValueError:
        raise DRFValidationError({"warehouses": "Send warehouse ids like 1,2,3."})


class JobWorkOrderViewSet(JobWorkBaseViewSet):
    queryset = JobWorkOrder.objects.select_related(
        "sales_order", "sales_order__customer", "product", "uom", "warehouse", "department",
        "created_by", "cancelled_by", "forced_by",
        "migrated_from_order", "migrated_by",
        "warehouse_updated_by", "manager_updated_by",
    ).prefetch_related(
        "assigned_members",
        "warehouse_members",
        "manager_members",
        "migrated_orders__uom",
        "stages__category",
        "stages__uom",
        "stages__assignments__worker",
        "stages__assignments__job_type__uom",
        "stages__assignments__receipts",
        "stages__assignments__issues",
        "stages__job_sheet__bom",
        "stages__job_sheet__lines__product",
    )
    serializer_class = JobWorkOrderSerializer
    date_filter_field = "order_date"
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_fields = [
        "status", "job_work_mode", "warehouse", "department",
        "sales_order", "product", "sales_order_item",
        "warehouse_status", "manager_status", "is_forced_order", "is_highlighted",
    ]
    search_fields = [
        "order_number", "sales_order__order_number", "sales_order__customer_po_ref",
        "sales_order__customer__name", "product__name", "product__product_code",
        "warehouse__name", "warehouse__code", "department__name",
    ]
    ordering_fields = ["order_date", "created_at", "order_number", "due_date", "status"]

    permission_map = {
        "list": PERM_VIEW,
        "retrieve": PERM_VIEW,
        "stock_check": PERM_VIEW,
        "reservations": PERM_VIEW,
        "accounts": PERM_VIEW,
        "update_status": PERM_VIEW,
        "raise_po": PERM_VIEW,
        "direct_pay": PERM_VIEW,
        "toggle_highlight": PERM_VIEW,
        "create": PERM_ORDER_CREATE,
        "partial_update": PERM_ORDER_EDIT,
        "cancel": PERM_ORDER_EDIT,
        "allocate_members": PERM_ORDER_EDIT,
        "migrate_mode": PERM_ORDER_EDIT,
        "payment_terms": PERM_ORDER_EDIT,
        "release_reservations": PERM_RESERVATION,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if not (is_company_admin(self.request.user, company) or has_accounts_access(self.request.user, company)):
            qs = qs.filter(
                Q(assigned_members=self.request.user)
                | Q(warehouse_members=self.request.user)
                | Q(manager_members=self.request.user)
            )
        due_from = self.request.query_params.get("due_from")
        if due_from:
            qs = qs.filter(due_date__gte=due_from)
        due_to = self.request.query_params.get("due_to")
        if due_to:
            qs = qs.filter(due_date__lte=due_to)
        assigned_member = self.request.query_params.get("assigned_member")
        if assigned_member and is_company_admin(self.request.user, company):
            qs = qs.filter(
                Q(assigned_members__id=assigned_member)
                | Q(warehouse_members__id=assigned_member)
                | Q(manager_members__id=assigned_member)
            )
        return qs.distinct()

    def filter_queryset(self, queryset):
        company = getattr(self.request, "company", None)
        if not can_view_client_details(self.request.user, company):
            self.search_fields = [
                f
                for f in self.search_fields
                if "customer" not in f
            ]
        return super().filter_queryset(queryset)

    def get_serializer_class(self):
        if self.action == "retrieve":
            return JobWorkOrderDetailSerializer
        return super().get_serializer_class()

    def _respond(self, order_id, code=http.HTTP_200_OK):
        order = self.get_queryset().prefetch_related("logs__stage__category", "logs__performed_by").get(pk=order_id)
        return Response(JobWorkOrderDetailSerializer(order, context=self.get_serializer_context()).data, status=code)

    def retrieve(self, request, *args, **kwargs):
        order = self.get_object()
        if order.status not in (JobWorkOrder.STATUS_COMPLETED, JobWorkOrder.STATUS_CANCELLED):
            if any(s.status == JobWorkStage.STATUS_LOCKED for s in order.stages.all()):
                svc.refresh_states(order)
                return self._respond(order.id)
        return super().retrieve(request, *args, **kwargs)

    # ---- create (normal or Admin Force Place Order) -------------------
    def create(self, request, *args, **kwargs):
        ser = JobWorkOrderCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        order = svc.create_job_order(
            self.get_company(), request.user,
            sales_order_item_id=d.get("sales_order_item"),
            product_id=d.get("product"),
            uom_id=d.get("uom"),
            qty_from_stock=d.get("qty_from_stock", 0),
            qty_for_job_work=d["qty_for_job_work"],
            delivery_mode=d["delivery_mode"],
            job_work_mode=d.get("job_work_mode", JobWorkOrder.MODE_EXTERNAL),
            warehouse_id=d.get("warehouse"),
            department_id=d.get("department"),
            order_date=d.get("order_date"),
            due_date=d.get("due_date"),
            remarks=d.get("remarks", ""),
            stages=d.get("stages", []),
            assigned_member_ids=d.get("assigned_members"),
            warehouse_member_ids=d.get("warehouse_members"),
            manager_member_ids=d.get("manager_members"),
            initial_worker_id=d.get("initial_worker"),
            initial_job_type_id=d.get("initial_job_type"),
            initial_rate=d.get("initial_rate"),
            initial_assignment_notes=d.get("initial_assignment_notes", ""),
            force_order=d.get("force_order", False),
            force_reason=d.get("force_reason", ""),
        )
        return self._respond(order.pk, http.HTTP_201_CREATED)

    # ---- edit order ---------------------------------------------------
    def partial_update(self, request, *args, **kwargs):
        order = self.get_object()
        ser = JobWorkOrderUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        svc.update_order(order.pk, request.user, ser.validated_data)
        return self._respond(order.pk)

    # ---- super admin / admin member allocation (Warehouse + Manager) --
    @action(detail=True, methods=["post"], url_path="allocate-members")
    def allocate_members(self, request, pk=None):
        company = self.get_company()
        if not is_company_admin(request.user, company):
            return Response(
                {"detail": "Only a super admin or admin can allocate members to job work."},
                status=http.HTTP_403_FORBIDDEN,
            )
        order = self.get_object()
        ser = AllocateMembersSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.allocate_members(
            order.pk,
            request.user,
            member_ids=ser.validated_data.get("member_ids"),
            warehouse_member_ids=ser.validated_data.get("warehouse_member_ids"),
            manager_member_ids=ser.validated_data.get("manager_member_ids"),
        )
        return self._respond(order.pk)

    # ---- individual Warehouse / Manager status update -----------------
    @action(detail=True, methods=["post"], url_path="update-status")
    def update_status(self, request, pk=None):
        order = self.get_object()
        ser = OrderRoleStatusUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.update_role_status(
            order.pk,
            request.user,
            scope=ser.validated_data.get("scope") or None,
            new_status=ser.validated_data["status"],
            note=ser.validated_data.get("note", ""),
        )
        return self._respond(order.pk)

    # ---- mid-way Internal <-> External migration ----------------------
    @action(detail=True, methods=["post"], url_path="migrate-mode")
    def migrate_mode(self, request, pk=None):
        order = self.get_object()
        ser = MigrateJobWorkModeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        updated_order, child_order = svc.migrate_job_work_mode(
            order.pk,
            request.user,
            target_mode=d["target_mode"],
            migration_type=d.get("migration_type", "switch"),
            migrate_qty=d.get("migrate_qty"),
            warehouse_id=d.get("warehouse"),
            department_id=d.get("department"),
            reason=d.get("reason", ""),
        )
        base_qs = self.get_queryset().prefetch_related("logs__stage__category", "logs__performed_by")
        ctx = self.get_serializer_context()
        updated_data = JobWorkOrderDetailSerializer(base_qs.get(pk=updated_order.pk), context=ctx).data
        child_data = (
            JobWorkOrderDetailSerializer(base_qs.get(pk=child_order.pk), context=ctx).data
            if child_order
            else None
        )
        return Response(
            {
                "order": updated_data,
                "migrated_order": child_data,
                "migration_type": d.get("migration_type", "switch"),
            },
            status=http.HTTP_200_OK,
        )

    # ---- Work Order Accounts & Multi-Term Payment Schedule ------------
    def _serialize_order_accounts(self, order, request):
        data = operations.get_order_accounts(order)
        ctx = {"request": request}
        return {
            "order_id": data["order_id"],
            "order_number": data["order_number"],
            "job_work_mode": data["job_work_mode"],
            "summary": data["summary"],
            "payable_breakdown": data["payable_breakdown"],
            "purchase_orders": data["purchase_orders"],
            "terms": JobWorkPaymentTermSerializer(data["terms"], many=True, context=ctx).data,
            "bills": JobWorkBillSerializer(data["bills"], many=True, context=ctx).data,
            "payments": JobWorkPaymentSerializer(data["payments"], many=True, context=ctx).data,
        }

    @action(detail=True, methods=["get"], url_path="accounts")
    def accounts(self, request, pk=None):
        order = self.get_object()
        return Response(self._serialize_order_accounts(order, request))

    @action(detail=True, methods=["post"], url_path="payment-terms")
    def payment_terms(self, request, pk=None):
        order = self.get_object()
        terms_in = request.data.get("terms") if isinstance(request.data, dict) else request.data
        if not isinstance(terms_in, list):
            raise DRFValidationError({"terms": "Send a list of payment terms."})
        operations.save_order_payment_terms(order.pk, request.user, terms_in)
        return Response(self._serialize_order_accounts(order, request))

    @action(detail=True, methods=["post"], url_path="raise-po")
    def raise_po(self, request, pk=None):
        """
        Manager / Admin raises a standard Draft Purchase Order (as-usual PO approval flow)
        for this Job Work Order.
        """
        order = self.get_object()
        company = self.get_company()
        data = request.data or {}
        po = operations.raise_jobwork_po(
            company,
            order.pk,
            request.user,
            worker_id=data.get("worker"),
            supplier_id=data.get("supplier"),
            quantity=data.get("quantity"),
            rate=data.get("rate"),
            expected_delivery=data.get("expected_delivery"),
            remarks=data.get("remarks", ""),
            auto_approve=False,
        )
        accounts_data = self._serialize_order_accounts(order, request)
        accounts_data["purchase_order"] = operations._serialize_po_summary(po)
        return Response(accounts_data, status=201)

    @action(detail=True, methods=["post"], url_path="direct-pay")
    def direct_pay(self, request, pk=None):
        """
        Admin Direct Pay: auto-generates & approves a Purchase Order and records the payment
        on this Job Work Order in one step.
        """
        order = self.get_object()
        company = self.get_company()
        data = request.data or {}
        result = operations.admin_direct_pay_order(
            company,
            order.pk,
            request.user,
            worker_id=data.get("worker"),
            supplier_id=data.get("supplier"),
            amount=data.get("amount"),
            tds_amount=data.get("tds_amount", 0),
            quantity=data.get("quantity"),
            rate=data.get("rate"),
            payment_date=data.get("payment_date"),
            payment_mode=data.get("payment_mode", "NEFT"),
            payment_reference=data.get("payment_reference", ""),
            term_label=data.get("term_label", ""),
            remarks=data.get("remarks", ""),
        )
        accounts_data = self._serialize_order_accounts(order, request)
        accounts_data["purchase_order"] = result["purchase_order"]
        accounts_data["po_auto_created"] = result["po_auto_created"]
        accounts_data["payment"] = JobWorkPaymentSerializer(result["payment"], context={"request": request}).data
        return Response(accounts_data, status=201)

    @action(detail=True, methods=["post"], url_path="toggle-highlight")
    def toggle_highlight(self, request, pk=None):
        """
        Admin-only action to highlight / unhighlight an ongoing job work order
        (e.g. after in-house work or for priority follow-up).
        """
        company = self.get_company()
        if not is_company_admin(request.user, company):
            return Response(
                {"detail": "Only Admin can highlight or unhighlight ongoing job works."},
                status=403,
            )
        order = self.get_object()
        data = request.data or {}
        next_val = data.get("is_highlighted")
        if next_val is None:
            order.is_highlighted = not order.is_highlighted
        else:
            order.is_highlighted = bool(next_val)
        if "highlight_note" in data:
            order.highlight_note = str(data.get("highlight_note") or "")[:255]
        elif not order.is_highlighted:
            order.highlight_note = ""
        order.save(update_fields=["is_highlighted", "highlight_note", "updated_at"])
        svc.log(
            order,
            "order_updated",
            f"Admin {'highlighted' if order.is_highlighted else 'unhighlighted'} ongoing job work."
            + (f" Note: {order.highlight_note}" if order.highlight_note else ""),
            request.user,
        )
        return self._respond(order.pk)

    # ---- stock check (request -> response) ---------------------------
    @action(detail=False, methods=["get"], url_path="stock-check")
    def stock_check(self, request):
        """
        GET /orders/stock-check/?sales_order=5            -> all warehouses
        GET /orders/stock-check/?sales_order=5&warehouses=1,3  -> only these
        """
        company = self.get_company()
        so_id = request.query_params.get("sales_order")
        if not so_id:
            raise DRFValidationError({"sales_order": "This query parameter is required."})

        so = SalesOrder.objects.select_related("customer").filter(company=company, pk=so_id).first()
        if not so:
            raise DRFValidationError({"sales_order": "Sales order not found."})

        lines = stock_check.check_sales_order(company, so, _parse_ids(request.query_params.get("warehouses")))
        show_client = can_view_client_details(request.user, company)
        return Response(
            {
                "sales_order": so.id,
                "sales_order_number": so.order_number,
                "sales_order_status": so.status,
                "customer_name": so.customer.name if show_client else "",
                "customer_po_ref": so.customer_po_ref if show_client else "",
                "delivery_date": so.delivery_date,
                "can_create_job_work": so.status in svc.ORDER_OPEN_SO_STATUSES,
                "lines": lines,
            }
        )

    # ---- cancel -------------------------------------------------------
    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        order = self.get_object()
        ser = ReasonSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.cancel_order(order.pk, request.user, ser.validated_data.get("reason", ""))
        return self._respond(order.pk)

    # ---- raw material reservations -----------------------------------
    @action(detail=True, methods=["get"], url_path="reservations")
    def reservations(self, request, pk=None):
        order = self.get_object()
        rows = [
            {
                "id": r.id,
                "product": r.product_id,
                "product_name": r.product.name,
                "product_code": r.product.product_code,
                "uom_code": r.uom.code,
                "reserved_qty": r.reserved_qty,
                "is_released": r.is_released,
                "released_at": r.released_at,
                "notes": r.notes,
            }
            for r in svc.active_reservations(order)
        ]
        return Response(rows)

    @action(detail=True, methods=["post"], url_path="release-reservations")
    def release_reservations(self, request, pk=None):
        order = self.get_object()
        ser = ReleaseReservationsSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        _, count = svc.release_reservations(order.pk, request.user, ser.validated_data.get("reservation_ids"))
        resp = self._respond(order.pk)
        resp.data["released_count"] = count
        return resp


class JobWorkStageViewSet(JobWorkBaseViewSet):
    """Stage level actions.  Every action returns the whole updated order."""

    queryset = JobWorkStage.objects.select_related("category", "uom", "job_order")
    serializer_class = JobWorkOrderSerializer  # not used directly
    date_filter_field = None
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {
        "retrieve": PERM_VIEW,
        "list": PERM_VIEW,
        "prepare_external": PERM_VIEW,
        "partial_update": PERM_ORDER_EDIT,
        "skip": PERM_ORDER_EDIT,
        "unskip": PERM_ORDER_EDIT,
        "confirm": PERM_STAGE_CONFIRM,
        "reopen": PERM_STAGE_CONFIRM,
    }

    def get_queryset(self):
        company = self.get_company()
        qs = JobWorkStage.objects.filter(job_order__company=company).select_related(
            "category", "uom", "job_order"
        )
        if not is_company_admin(self.request.user, company):
            qs = qs.filter(
                Q(job_order__assigned_members=self.request.user)
                | Q(job_order__warehouse_members=self.request.user)
                | Q(job_order__manager_members=self.request.user)
            ).distinct()
        return qs

    def _respond(self, order_id):
        order = (
            JobWorkOrder.objects.filter(company=self.get_company())
            .select_related(
                "sales_order", "sales_order__customer", "product", "uom",
                "created_by", "cancelled_by", "forced_by",
                "warehouse_updated_by", "manager_updated_by",
            )
            .prefetch_related(
                "assigned_members",
                "warehouse_members",
                "manager_members",
                "stages__category",
                "stages__uom",
                "stages__assignments__worker",
                "stages__assignments__job_type__uom",
                "stages__assignments__receipts",
                "stages__assignments__issues",
                "stages__job_sheet__bom",
                "stages__job_sheet__lines__product",
                "logs__stage__category",
                "logs__performed_by",
            )
            .get(pk=order_id)
        )
        return Response(JobWorkOrderDetailSerializer(order, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"], url_path="prepare-external")
    def prepare_external(self, request, pk=None):
        """
        Ensures an active stage on an External Job Work Order has an auto-linked
        assignment to the order's External Warehouse so the user can directly
        Issue Material DC without a separate 'Assign Worker' step.
        """
        stage = self.get_object()
        qty = (request.data or {}).get("qty")
        assignment = operations.ensure_external_stage_assignment(stage.pk, request.user, qty=qty)
        resp = self._respond(stage.job_order_id)
        resp.data["assignment_id"] = assignment.pk
        return resp

    def partial_update(self, request, *args, **kwargs):
        stage = self.get_object()
        ser = StageUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        order = svc.update_stage(stage.pk, request.user, ser.validated_data)
        return self._respond(order.pk)

    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request, pk=None):
        stage = self.get_object()
        ser = StageConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        order = svc.confirm_stage(
            stage.pk, request.user,
            completed_qty=ser.validated_data.get("completed_qty"),
            remarks=ser.validated_data.get("remarks", ""),
        )
        return self._respond(order.pk)

    @action(detail=True, methods=["post"], url_path="reopen")
    def reopen(self, request, pk=None):
        stage = self.get_object()
        ser = ReasonSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        order = svc.reopen_stage(stage.pk, request.user, ser.validated_data.get("reason", ""))
        return self._respond(order.pk)

    @action(detail=True, methods=["post"], url_path="skip")
    def skip(self, request, pk=None):
        stage = self.get_object()
        ser = StageSkipSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        order = svc.skip_stage(
            stage.pk, request.user,
            ser.validated_data["skip_reason_type"],
            ser.validated_data.get("skip_reason", ""),
        )
        return self._respond(order.pk)

    @action(detail=True, methods=["post"], url_path="unskip")
    def unskip(self, request, pk=None):
        stage = self.get_object()
        order = svc.unskip_stage(stage.pk, request.user)
        return self._respond(order.pk)


# ═════════════════════ Setup / diagnostics ═════════════════════
class JobWorkStatusView(CompanyScopedAPIView):
    """
    GET /api/jobwork/status/
    Open to every logged-in member of the company.  Tells the screen what
    is missing (setup not run, permission not given ...) so problems are
    shown clearly instead of an empty table.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        codes = [c for c, _, _ in ALL_PERMISSIONS]
        existing = set(Permission.objects.filter(code__in=codes).values_list("code", flat=True))
        missing = [c for c in codes if c not in existing]
        alloc_roles = get_user_allocation_roles(request.user, company)

        return Response(
            {
                "is_admin": is_company_admin(request.user, company),
                "can_view_client_details": can_view_client_details(request.user, company),
                "permissions_ready": not missing,
                "missing_permissions": missing,
                "categories_count": JobWorkCategory.objects.filter(company=company).count(),
                "access": {c: has_jobwork_permission(request.user, company, c) for c in codes},
                "allocation_roles": alloc_roles,
            }
        )


class JobWorkSetupView(CompanyScopedAPIView):
    """POST /api/jobwork/setup/  – admin only. Same as the seed command, for this company."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        company = self.get_company()
        if not is_company_admin(request.user, company):
            return Response(
                {"detail": "Only an admin can run the job work setup."},
                status=http.HTTP_403_FORBIDDEN,
            )
        return Response(run_setup(company))


class JobWorkCompanyMembersView(CompanyScopedAPIView):
    """GET /api/jobwork/members/ — Super Admin / Admin list of company users eligible for job work allocation."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        if not is_company_admin(request.user, company):
            return Response(
                {"detail": "Only an admin or super admin can view allocatable team members."},
                status=http.HTTP_403_FORBIDDEN,
            )
        from django.contrib.auth import get_user_model

        UserModel = get_user_model()
        members = (
            UserModel.objects.filter(companies=company, is_active=True)
            .prefetch_related("roles")
            .order_by("first_name", "username")
            .distinct()
        )
        rows = []
        for u in members:
            role_names = [
                r.display_name or r.name
                for r in u.roles.all()
                if r.company_id == company.id
            ]
            full_name = (u.get_full_name() or "").strip() or u.username
            rows.append(
                {
                    "id": u.id,
                    "username": u.username,
                    "name": full_name,
                    "email": u.email,
                    "is_superuser": u.is_superuser,
                    "roles": role_names,
                }
            )
        return Response(rows)


class JobWorkDashboardView(CompanyScopedAPIView):
    """GET /api/jobwork/dashboard/ — Control Tower KPIs, charts, stage pipeline, and worker scorecard."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW}

    def get(self, request):
        company = self.get_company()
        date_from = request.query_params.get("date_from") or None
        date_to = request.query_params.get("date_to") or None
        job_work_mode = request.query_params.get("job_work_mode") or None
        return Response(
            operations.get_dashboard_analytics(
                company,
                user=request.user,
                date_from=date_from,
                date_to=date_to,
                job_work_mode=job_work_mode,
            )
        )


def _operation_queryset(company, resource, user=None):
    allowed = _allowed_order_ids(company, user) if user is not None else None

    if resource == "assignments":
        qs = (
            JobWorkAssignment.objects.filter(stage__job_order__company=company)
            .select_related(
                "worker",
                "job_type__uom",
                "stage__category",
                "stage__job_order__product",
                "stage__job_order__uom",
                "stage__job_order__warehouse",
                "stage__job_order__sales_order__customer",
            )
            .prefetch_related("receipts", "issues")
        )
        if allowed is not None:
            qs = qs.filter(stage__job_order_id__in=allowed)
        return qs, JobWorkAssignmentSerializer
    if resource == "issues":
        qs = (
            JobWorkIssue.objects.filter(company=company)
            .select_related(
                "warehouse",
                "posted_by",
                "forced_by",
                "delivery_challan",
                "assignment__worker",
                "assignment__job_type",
                "assignment__stage__category",
                "assignment__stage__job_order__sales_order",
                "assignment__stage__job_order__product",
            )
            .prefetch_related("lines__product", "lines__uom")
        )
        if allowed is not None:
            qs = qs.filter(assignment__stage__job_order_id__in=allowed)
        return qs, JobWorkIssueSerializer
    if resource == "receipts":
        qs = (
            JobWorkStageReceipt.objects.filter(company=company)
            .select_related(
                "warehouse",
                "output_product",
                "uom",
                "received_by",
                "assignment__worker",
                "assignment__job_type",
                "assignment__stage__category",
                "assignment__stage__job_order",
            )
            .prefetch_related("shortages", "bill_lines__bill")
        )
        if allowed is not None:
            qs = qs.filter(assignment__stage__job_order_id__in=allowed)
        return qs, JobWorkStageReceiptSerializer
    if resource == "shortages":
        qs = JobWorkShortage.objects.filter(
            assignment__stage__job_order__company=company
        ).select_related(
            "receipt",
            "waived_by",
            "assignment__worker",
            "assignment__stage__category",
            "assignment__stage__job_order",
        )
        if allowed is not None:
            qs = qs.filter(assignment__stage__job_order_id__in=allowed)
        return qs, JobWorkShortageSerializer
    if resource == "sheets":
        qs = (
            JobWorkJobSheet.objects.filter(stage__job_order__company=company)
            .select_related(
                "bom",
                "generated_by",
                "stage__category",
                "stage__uom",
                "stage__job_order__product",
                "stage__job_order__sales_order__customer",
            )
            .prefetch_related("lines__product")
        )
        if allowed is not None:
            qs = qs.filter(stage__job_order_id__in=allowed)
        return qs, JobWorkJobSheetSerializer
    if resource == "bills":
        qs = (
            JobWorkBill.objects.filter(company=company)
            .select_related("worker", "created_by", "approved_by", "paid_by")
            .prefetch_related(
                "payments__recorded_by",
                "lines__receipt__output_product",
                "lines__receipt__uom",
                "lines__assignment__job_type",
                "lines__assignment__stage__category",
                "lines__assignment__stage__job_order",
            )
        )
        if allowed is not None:
            qs = qs.filter(lines__assignment__stage__job_order_id__in=allowed).distinct()
        return qs, JobWorkBillSerializer
    if resource == "payments":
        qs = JobWorkPayment.objects.filter(company=company).select_related(
            "job_order", "bill", "payment_term", "worker", "recorded_by"
        )
        if allowed is not None:
            qs = qs.filter(
                Q(job_order_id__in=allowed)
                | Q(bill__lines__assignment__stage__job_order_id__in=allowed)
            ).distinct()
        return qs, JobWorkPaymentSerializer
    raise DRFValidationError("Unknown job work resource.")


from rest_framework.parsers import FormParser, JSONParser, MultiPartParser


class JobWorkOperationsView(CompanyScopedAPIView):
    """Phase 3-7 transactional list/create endpoints; strictly RBAC, member & tenant-scoped."""

    parser_classes = [MultiPartParser, FormParser, JSONParser]
    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW, "post": PERM_ORDER_EDIT}

    def get(self, request, resource):
        company = self.get_company()
        qs, serializer = _operation_queryset(company, resource, user=request.user)

        order_id = request.query_params.get("order")
        stage_id = request.query_params.get("stage")
        worker_id = request.query_params.get("worker")
        bill_id = request.query_params.get("bill")
        status_filter = request.query_params.get("status")
        unbilled = request.query_params.get("unbilled")
        date_from = request.query_params.get("date_from")
        date_to = request.query_params.get("date_to")
        job_work_mode = (request.query_params.get("job_work_mode") or "").strip().lower()
        if job_work_mode not in (JobWorkOrder.MODE_EXTERNAL, JobWorkOrder.MODE_INTERNAL):
            job_work_mode = ""

        if resource == "assignments":
            if job_work_mode:
                qs = qs.filter(stage__job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(stage_id=stage_id)
            if worker_id:
                qs = qs.filter(worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
            if date_from:
                qs = qs.filter(assigned_date__gte=date_from)
            if date_to:
                qs = qs.filter(assigned_date__lte=date_to)
        elif resource == "issues":
            if job_work_mode:
                qs = qs.filter(assignment__stage__job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(assignment__stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(assignment__stage_id=stage_id)
            if worker_id:
                qs = qs.filter(assignment__worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
            if date_from:
                qs = qs.filter(issue_date__gte=date_from)
            if date_to:
                qs = qs.filter(issue_date__lte=date_to)
        elif resource == "receipts":
            if job_work_mode:
                qs = qs.filter(assignment__stage__job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(assignment__stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(assignment__stage_id=stage_id)
            if worker_id:
                qs = qs.filter(assignment__worker_id=worker_id)
            if unbilled and unbilled.lower() == "true":
                qs = qs.exclude(
                    bill_lines__bill__status__in=[
                        JobWorkBill.STATUS_DRAFT,
                        JobWorkBill.STATUS_APPROVED,
                        JobWorkBill.STATUS_PARTIALLY_PAID,
                        JobWorkBill.STATUS_PAID,
                    ]
                )
            if date_from:
                qs = qs.filter(receipt_date__gte=date_from)
            if date_to:
                qs = qs.filter(receipt_date__lte=date_to)
        elif resource == "shortages":
            if job_work_mode:
                qs = qs.filter(assignment__stage__job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(assignment__stage__job_order_id=order_id)
            if worker_id:
                qs = qs.filter(assignment__worker_id=worker_id)
            if status_filter == "waived":
                qs = qs.filter(is_waived=True)
            elif status_filter == "active":
                qs = qs.filter(is_waived=False)
            if date_from:
                qs = qs.filter(shortage_date__gte=date_from)
            if date_to:
                qs = qs.filter(shortage_date__lte=date_to)
        elif resource == "sheets":
            if job_work_mode:
                qs = qs.filter(stage__job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(stage_id=stage_id)
            if date_from:
                qs = qs.filter(sheet_date__gte=date_from)
            if date_to:
                qs = qs.filter(sheet_date__lte=date_to)
        elif resource == "bills":
            if job_work_mode:
                qs = qs.filter(lines__assignment__stage__job_order__job_work_mode=job_work_mode).distinct()
            if order_id:
                qs = qs.filter(lines__assignment__stage__job_order_id=order_id).distinct()
            if worker_id:
                qs = qs.filter(worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
            if date_from:
                qs = qs.filter(bill_date__gte=date_from)
            if date_to:
                qs = qs.filter(bill_date__lte=date_to)
        elif resource == "payments":
            if job_work_mode:
                qs = qs.filter(job_order__job_work_mode=job_work_mode)
            if order_id:
                qs = qs.filter(
                    Q(job_order_id=order_id)
                    | Q(bill__lines__assignment__stage__job_order_id=order_id)
                ).distinct()
            if worker_id:
                qs = qs.filter(worker_id=worker_id)
            if bill_id:
                qs = qs.filter(bill_id=bill_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
            if date_from:
                qs = qs.filter(payment_date__gte=date_from)
            if date_to:
                qs = qs.filter(payment_date__lte=date_to)

        return Response(serializer(qs, many=True, context={"request": request}).data)

    def post(self, request, resource):
        company, data = self.get_company(), request.data
        allowed = _allowed_order_ids(company, request.user)

        if resource == "assignments":
            stage = JobWorkStage.objects.filter(job_order__company=company, pk=data.get("stage")).first()
            worker = JobWorker.objects.filter(company=company, pk=data.get("worker")).first()
            job_type = JobWorkType.objects.filter(company=company, pk=data.get("job_type")).first()
            if not all((stage, worker, job_type)):
                raise DRFValidationError("Invalid stage, worker or job type.")
            if allowed is not None and stage.job_order_id not in allowed:
                return Response(
                    {"detail": "You are not allocated to this job work order."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.assign(
                stage,
                worker,
                job_type,
                data.get("assigned_qty"),
                data.get("rate"),
                request.user,
                data.get("due_date") or None,
                data.get("notes", ""),
                assigned_date=data.get("assigned_date") or None,
            )
            return Response(JobWorkAssignmentSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "issues":
            assignment = (
                JobWorkAssignment.objects.filter(stage__job_order__company=company, pk=data.get("assignment"))
                .select_related("stage")
                .first()
            )
            from apps.delivery.models import JobWorkChallan
            from apps.inventory.models import Warehouse
            from apps.product.models import Product, UnitOfMeasure

            warehouse = Warehouse.objects.filter(company=company, pk=data.get("warehouse")).first()
            if not assignment or not warehouse:
                raise DRFValidationError("Invalid assignment or warehouse.")
            if allowed is not None and assignment.stage.job_order_id not in allowed:
                return Response(
                    {"detail": "You are not allocated to this job work order."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            delivery_challan = None
            if data.get("delivery_challan"):
                delivery_challan = JobWorkChallan.objects.filter(
                    company=company, pk=data.get("delivery_challan")
                ).first()
                if not delivery_challan:
                    raise DRFValidationError({"delivery_challan": "Invalid delivery challan."})
            lines = []
            for x in data.get("lines", []):
                product = Product.objects.filter(company=company, pk=x.get("product")).first()
                uom = UnitOfMeasure.objects.filter(company=company, pk=x.get("uom")).first()
                if not product or not uom:
                    raise DRFValidationError("Invalid issue line.")
                lines.append(
                    {
                        "product": product,
                        "uom": uom,
                        "qty": x.get("qty"),
                        "rolls_issued": x.get("rolls_issued", 0),
                        "pullers_issued": x.get("pullers_issued", 0),
                        "deduction_rate": x.get("deduction_rate", 0),
                    }
                )
            row = operations.issue(
                company,
                assignment,
                warehouse,
                lines,
                request.user,
                data.get("issue_date") or timezone.localdate(),
                data.get("remarks", ""),
                expected_return_date=data.get("expected_return_date") or None,
                transport_name=data.get("transport_name", ""),
                lr_number=data.get("lr_number", ""),
                vehicle_number=data.get("vehicle_number", ""),
                driver_name=data.get("driver_name", ""),
                delivery_challan=delivery_challan,
                force_issue=bool(data.get("force_issue")),
                force_reason=data.get("force_reason", ""),
                defer_inventory_update=bool(data.get("defer_inventory_update")),
            )
            return Response(JobWorkIssueSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "receipts":
            assignment = (
                JobWorkAssignment.objects.filter(stage__job_order__company=company, pk=data.get("assignment"))
                .select_related("stage")
                .first()
            )
            from apps.inventory.models import Warehouse
            from apps.product.models import Product, UnitOfMeasure

            warehouse = Warehouse.objects.filter(company=company, pk=data.get("warehouse")).first()
            product = Product.objects.filter(company=company, pk=data.get("output_product")).first()
            uom = UnitOfMeasure.objects.filter(company=company, pk=data.get("uom")).first()
            if not all((assignment, warehouse, product, uom)):
                raise DRFValidationError("Invalid receipt fields.")
            if allowed is not None and assignment.stage.job_order_id not in allowed:
                return Response(
                    {"detail": "You are not allocated to this job work order."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.receive(
                company,
                assignment,
                warehouse,
                product,
                uom,
                data.get("good_qty", 0),
                data.get("waste_qty", 0),
                data.get("rejected_qty", 0),
                data.get("rolls_used", 0),
                data.get("pullers_used", 0),
                request.user,
                data.get("receipt_date") or timezone.localdate(),
                data.get("remarks", ""),
                damaged_qty=data.get("damaged_qty", 0),
                missing_qty=data.get("missing_qty", 0),
                damage_deduction_rate=data.get("damage_deduction_rate", 0),
                missing_deduction_rate=data.get("missing_deduction_rate", 0),
                damage_notes=data.get("damage_notes", ""),
                damage_report=data.get("damage_report", ""),
                damage_photo=request.FILES.get("damage_photo"),
            )
            return Response(JobWorkStageReceiptSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "sheets":
            stage = JobWorkStage.objects.filter(job_order__company=company, pk=data.get("stage")).first()
            if not stage:
                raise DRFValidationError("Invalid stage.")
            if allowed is not None and stage.job_order_id not in allowed:
                return Response(
                    {"detail": "You are not allocated to this job work order."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.generate_job_sheet(
                stage,
                data.get("cut_length_inches"),
                request.user,
                zip_end_type=data.get("zip_end_type") or JobWorkJobSheet.ZIP_END_NONE,
                sheet_date=data.get("sheet_date") or None,
            )
            return Response(JobWorkJobSheetSerializer(row, context={"request": request}).data)

        if resource == "bills":
            worker = JobWorker.objects.filter(company=company, pk=data.get("worker")).first()
            if not worker:
                raise DRFValidationError("Invalid worker.")
            receipt_ids = data.get("receipt_ids", [])
            if allowed is not None and receipt_ids:
                forbidden = JobWorkStageReceipt.objects.filter(
                    company=company, pk__in=receipt_ids
                ).exclude(assignment__stage__job_order_id__in=allowed).exists()
                if forbidden:
                    return Response(
                        {"detail": "You are not allocated to one or more receipts in this bill."},
                        status=http.HTTP_403_FORBIDDEN,
                    )
            row = operations.make_bill(
                company,
                worker,
                receipt_ids,
                request.user,
                data.get("bill_date") or timezone.localdate(),
                data.get("remarks", ""),
                gst_percent=data.get("gst_percent", 0),
                tds_percent=data.get("tds_percent", 0),
            )
            return Response(JobWorkBillSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "payments":
            if not has_jobwork_permission(request.user, company, PERM_STAGE_CONFIRM):
                return Response(
                    {"detail": f"You need the '{PERM_STAGE_CONFIRM}' permission to record payments."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            order_id = data.get("job_order") or None
            if allowed is not None and order_id and int(order_id) not in allowed:
                return Response(
                    {"detail": "You are not allocated to this job work order."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.record_payment(
                company,
                request.user,
                job_order_id=order_id,
                bill_id=data.get("bill") or None,
                worker_id=data.get("worker") or None,
                payment_term_id=data.get("payment_term") or None,
                payment_type=data.get("payment_type") or JobWorkPayment.TYPE_ADVANCE,
                term_label=data.get("term_label", ""),
                payment_date=data.get("payment_date") or None,
                amount=data.get("amount"),
                tds_amount=data.get("tds_amount", 0),
                payment_mode=data.get("payment_mode", "NEFT"),
                payment_reference=data.get("payment_reference", ""),
                remarks=data.get("remarks", ""),
            )
            return Response(JobWorkPaymentSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        raise DRFValidationError("Unknown job work resource.")


class JobWorkOperationDetailView(CompanyScopedAPIView):
    """GET /api/jobwork/operations/<resource>/<int:pk>/ — Single operational record (for print & detail views)."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW}

    def get(self, request, resource, pk):
        company = self.get_company()
        qs, serializer = _operation_queryset(company, resource, user=request.user)
        obj = qs.filter(pk=pk).first()
        if not obj and resource == "sheets":
            # Also support fetching a cutting job sheet by stage_id for print convenience.
            obj = qs.filter(stage_id=pk).first()
        if not obj:
            return Response({"detail": "Record not found."}, status=http.HTTP_404_NOT_FOUND)
        return Response(serializer(obj, context={"request": request}).data)


class JobWorkOperationActionView(CompanyScopedAPIView):
    """POST /api/jobwork/operations/<resource>/<int:pk>/<str:action_name>/ — Lifecycle transitions."""

    permission_classes = [JobWorkPermission]
    permission_map = {"post": PERM_ORDER_EDIT}

    def post(self, request, resource, pk, action_name):
        company = self.get_company()
        data = request.data or {}

        qs, _ = _operation_queryset(company, resource, user=request.user)
        if not qs.filter(pk=pk).exists():
            return Response({"detail": "Record not found."}, status=http.HTTP_404_NOT_FOUND)

        if resource == "assignments" and action_name == "cancel":
            row = operations.cancel_assignment(company, pk, request.user, data.get("reason", ""))
            return Response(JobWorkAssignmentSerializer(row, context={"request": request}).data)

        if resource == "shortages" and action_name == "waive":
            if not has_jobwork_permission(request.user, company, PERM_STAGE_CONFIRM):
                return Response(
                    {"detail": f"You need the '{PERM_STAGE_CONFIRM}' permission to waive shortages."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.waive_shortage(company, pk, request.user, data.get("reason", ""))
            return Response(JobWorkShortageSerializer(row, context={"request": request}).data)

        if resource == "bills" and action_name in ("approve", "pay", "cancel"):
            if not has_jobwork_permission(request.user, company, PERM_STAGE_CONFIRM):
                return Response(
                    {"detail": f"You need the '{PERM_STAGE_CONFIRM}' permission to {action_name} bills."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            if action_name == "approve":
                row = operations.approve_bill(company, pk, request.user)
            elif action_name == "pay":
                row = operations.pay_bill(
                    company,
                    pk,
                    request.user,
                    payment_mode=data.get("payment_mode", ""),
                    payment_reference=data.get("payment_reference", ""),
                    amount=data.get("amount"),
                    tds_amount=data.get("tds_amount", 0),
                    payment_date=data.get("payment_date") or None,
                    term_label=data.get("term_label", ""),
                    payment_type=data.get("payment_type") or None,
                    payment_term_id=data.get("payment_term") or None,
                    remarks=data.get("remarks", ""),
                )
            else:
                row = operations.cancel_bill(company, pk, request.user, data.get("reason", ""))
            return Response(JobWorkBillSerializer(row, context={"request": request}).data)

        if resource == "payments" and action_name == "cancel":
            if not has_jobwork_permission(request.user, company, PERM_STAGE_CONFIRM):
                return Response(
                    {"detail": f"You need the '{PERM_STAGE_CONFIRM}' permission to cancel payments."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            row = operations.cancel_payment(company, pk, request.user, data.get("reason", ""))
            return Response(JobWorkPaymentSerializer(row, context={"request": request}).data)

        raise DRFValidationError("Unknown operation action.")


class JobWorkLedgerView(CompanyScopedAPIView):
    """GET /api/jobwork/ledger/?worker=<id>&date_from=...&date_to=... — Party-wise Accounts Ledger."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW}

    def get(self, request):
        company = self.get_company()
        worker_id = request.query_params.get("worker") or None
        date_from = request.query_params.get("date_from") or None
        date_to = request.query_params.get("date_to") or None
        data = operations.get_worker_ledger(
            company, worker_id=worker_id, date_from=date_from, date_to=date_to, user=request.user
        )
        return Response(data)


