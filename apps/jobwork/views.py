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
    has_jobwork_permission,
    is_company_admin,
)
from .serializers import (
    ItemRollSpecSerializer,
    JobWorkCategorySerializer,
    JobWorkerRateSerializer,
    JobWorkerSerializer,
    JobWorkOrderCreateSerializer,
    JobWorkOrderDetailSerializer,
    JobWorkOrderSerializer,
    JobWorkOrderUpdateSerializer,
    JobWorkTypeSerializer,
    ReasonSerializer,
    ReleaseReservationsSerializer,
    StageConfirmSerializer,
    StageSkipSerializer,
    StageUpdateSerializer,
    JobWorkAssignmentSerializer, JobWorkIssueSerializer, JobWorkStageReceiptSerializer,
    JobWorkShortageSerializer, JobWorkJobSheetSerializer, JobWorkBillSerializer,
)
from .services import job_order as svc
from .services.setup import run_setup
from .services import stock_check
from .services import operations


class JobWorkBaseViewSet(SoftDeleteMixin, CompanyScopedViewSet):
    """Common behaviour: company scoped, soft delete, audit fields, permissions."""

    permission_classes = [JobWorkPermission]
    permission_map = MASTER_PERMISSION_MAP
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]

    def get_queryset(self):
        qs = super().get_queryset()
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == "true")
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
        "sales_order", "sales_order__customer", "product", "uom", "created_by", "cancelled_by"
    ).prefetch_related(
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
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_fields = ["status", "sales_order", "product", "sales_order_item"]
    search_fields = [
        "order_number", "sales_order__order_number", "sales_order__customer_po_ref",
        "sales_order__customer__name", "product__name", "product__product_code",
    ]
    ordering_fields = ["created_at", "order_number", "due_date", "status"]

    permission_map = {
        "list": PERM_VIEW,
        "retrieve": PERM_VIEW,
        "stock_check": PERM_VIEW,
        "reservations": PERM_VIEW,
        "create": PERM_ORDER_CREATE,
        "partial_update": PERM_ORDER_EDIT,
        "cancel": PERM_ORDER_EDIT,
        "release_reservations": PERM_RESERVATION,
    }

    def get_serializer_class(self):
        if self.action == "retrieve":
            return JobWorkOrderDetailSerializer
        return super().get_serializer_class()

    def _respond(self, order_id, code=http.HTTP_200_OK):
        order = self.get_queryset().prefetch_related("logs__stage__category", "logs__performed_by").get(pk=order_id)
        return Response(JobWorkOrderDetailSerializer(order, context=self.get_serializer_context()).data, status=code)

    # ---- create -------------------------------------------------------
    def create(self, request, *args, **kwargs):
        ser = JobWorkOrderCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        order = svc.create_job_order(
            self.get_company(), request.user,
            sales_order_item_id=d["sales_order_item"],
            qty_from_stock=d.get("qty_from_stock", 0),
            qty_for_job_work=d["qty_for_job_work"],
            delivery_mode=d["delivery_mode"],
            due_date=d.get("due_date"),
            remarks=d.get("remarks", ""),
            stages=d.get("stages", []),
        )
        return self._respond(order.pk, http.HTTP_201_CREATED)

    # ---- edit order ---------------------------------------------------
    def partial_update(self, request, *args, **kwargs):
        order = self.get_object()
        ser = JobWorkOrderUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        svc.update_order(order.pk, request.user, ser.validated_data)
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
        return Response(
            {
                "sales_order": so.id,
                "sales_order_number": so.order_number,
                "sales_order_status": so.status,
                "customer_name": so.customer.name,
                "customer_po_ref": so.customer_po_ref,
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
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {
        "retrieve": PERM_VIEW,
        "list": PERM_VIEW,
        "partial_update": PERM_ORDER_EDIT,
        "skip": PERM_ORDER_EDIT,
        "unskip": PERM_ORDER_EDIT,
        "confirm": PERM_STAGE_CONFIRM,
        "reopen": PERM_STAGE_CONFIRM,
    }

    def get_queryset(self):
        company = self.get_company()
        return JobWorkStage.objects.filter(job_order__company=company).select_related(
            "category", "uom", "job_order"
        )

    def _respond(self, order_id):
        order = (
            JobWorkOrder.objects.filter(company=self.get_company())
            .select_related("sales_order", "sales_order__customer", "product", "uom", "created_by", "cancelled_by")
            .prefetch_related(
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

        return Response(
            {
                "is_admin": is_company_admin(request.user, company),
                "permissions_ready": not missing,
                "missing_permissions": missing,
                "categories_count": JobWorkCategory.objects.filter(company=company).count(),
                "access": {c: has_jobwork_permission(request.user, company, c) for c in codes},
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


class JobWorkDashboardView(CompanyScopedAPIView):
    """GET /api/jobwork/dashboard/ — Control Tower KPIs, stage pipeline, and worker scorecard."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW}

    def get(self, request):
        company = self.get_company()
        return Response(operations.get_dashboard_analytics(company))


def _operation_queryset(company, resource):
    if resource == "assignments":
        return (
            JobWorkAssignment.objects.filter(stage__job_order__company=company)
            .select_related(
                "worker",
                "job_type__uom",
                "stage__category",
                "stage__job_order__product",
                "stage__job_order__uom",
                "stage__job_order__sales_order__customer",
            )
            .prefetch_related("receipts", "issues"),
            JobWorkAssignmentSerializer,
        )
    if resource == "issues":
        return (
            JobWorkIssue.objects.filter(company=company)
            .select_related(
                "warehouse",
                "posted_by",
                "delivery_challan",
                "assignment__worker",
                "assignment__job_type",
                "assignment__stage__category",
                "assignment__stage__job_order__sales_order",
                "assignment__stage__job_order__product",
            )
            .prefetch_related("lines__product", "lines__uom"),
            JobWorkIssueSerializer,
        )
    if resource == "receipts":
        return (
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
            .prefetch_related("shortages", "bill_lines__bill"),
            JobWorkStageReceiptSerializer,
        )
    if resource == "shortages":
        return (
            JobWorkShortage.objects.filter(assignment__stage__job_order__company=company).select_related(
                "receipt",
                "waived_by",
                "assignment__worker",
                "assignment__stage__category",
                "assignment__stage__job_order",
            ),
            JobWorkShortageSerializer,
        )
    if resource == "sheets":
        return (
            JobWorkJobSheet.objects.filter(stage__job_order__company=company)
            .select_related(
                "bom",
                "generated_by",
                "stage__category",
                "stage__uom",
                "stage__job_order__product",
                "stage__job_order__sales_order__customer",
            )
            .prefetch_related("lines__product"),
            JobWorkJobSheetSerializer,
        )
    if resource == "bills":
        return (
            JobWorkBill.objects.filter(company=company)
            .select_related("worker", "created_by", "approved_by", "paid_by")
            .prefetch_related(
                "lines__receipt__output_product",
                "lines__receipt__uom",
                "lines__assignment__job_type",
                "lines__assignment__stage__category",
                "lines__assignment__stage__job_order",
            ),
            JobWorkBillSerializer,
        )
    raise DRFValidationError("Unknown job work resource.")


class JobWorkOperationsView(CompanyScopedAPIView):
    """Phase 3-7 transactional list/create endpoints; strictly RBAC & tenant-scoped."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW, "post": PERM_ORDER_EDIT}

    def get(self, request, resource):
        company = self.get_company()
        qs, serializer = _operation_queryset(company, resource)

        order_id = request.query_params.get("order")
        stage_id = request.query_params.get("stage")
        worker_id = request.query_params.get("worker")
        status_filter = request.query_params.get("status")
        unbilled = request.query_params.get("unbilled")

        if resource == "assignments":
            if order_id:
                qs = qs.filter(stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(stage_id=stage_id)
            if worker_id:
                qs = qs.filter(worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
        elif resource == "issues":
            if order_id:
                qs = qs.filter(assignment__stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(assignment__stage_id=stage_id)
            if worker_id:
                qs = qs.filter(assignment__worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)
        elif resource == "receipts":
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
                        JobWorkBill.STATUS_PAID,
                    ]
                )
        elif resource == "shortages":
            if order_id:
                qs = qs.filter(assignment__stage__job_order_id=order_id)
            if worker_id:
                qs = qs.filter(assignment__worker_id=worker_id)
            if status_filter == "waived":
                qs = qs.filter(is_waived=True)
            elif status_filter == "active":
                qs = qs.filter(is_waived=False)
        elif resource == "sheets":
            if order_id:
                qs = qs.filter(stage__job_order_id=order_id)
            if stage_id:
                qs = qs.filter(stage_id=stage_id)
        elif resource == "bills":
            if worker_id:
                qs = qs.filter(worker_id=worker_id)
            if status_filter:
                qs = qs.filter(status=status_filter)

        return Response(serializer(qs, many=True, context={"request": request}).data)

    def post(self, request, resource):
        company, data = self.get_company(), request.data
        if resource == "assignments":
            stage = JobWorkStage.objects.filter(job_order__company=company, pk=data.get("stage")).first()
            worker = JobWorker.objects.filter(company=company, pk=data.get("worker")).first()
            job_type = JobWorkType.objects.filter(company=company, pk=data.get("job_type")).first()
            if not all((stage, worker, job_type)):
                raise DRFValidationError("Invalid stage, worker or job type.")
            row = operations.assign(
                stage,
                worker,
                job_type,
                data.get("assigned_qty"),
                data.get("rate"),
                request.user,
                data.get("due_date") or None,
                data.get("notes", ""),
            )
            return Response(JobWorkAssignmentSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "issues":
            assignment = JobWorkAssignment.objects.filter(
                stage__job_order__company=company, pk=data.get("assignment")
            ).first()
            from apps.delivery.models import JobWorkChallan
            from apps.inventory.models import Warehouse
            from apps.product.models import Product, UnitOfMeasure

            warehouse = Warehouse.objects.filter(company=company, pk=data.get("warehouse")).first()
            if not assignment or not warehouse:
                raise DRFValidationError("Invalid assignment or warehouse.")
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
            )
            return Response(JobWorkIssueSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "receipts":
            assignment = JobWorkAssignment.objects.filter(
                stage__job_order__company=company, pk=data.get("assignment")
            ).first()
            from apps.inventory.models import Warehouse
            from apps.product.models import Product, UnitOfMeasure

            warehouse = Warehouse.objects.filter(company=company, pk=data.get("warehouse")).first()
            product = Product.objects.filter(company=company, pk=data.get("output_product")).first()
            uom = UnitOfMeasure.objects.filter(company=company, pk=data.get("uom")).first()
            if not all((assignment, warehouse, product, uom)):
                raise DRFValidationError("Invalid receipt fields.")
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
            )
            return Response(JobWorkStageReceiptSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        if resource == "sheets":
            stage = JobWorkStage.objects.filter(job_order__company=company, pk=data.get("stage")).first()
            if not stage:
                raise DRFValidationError("Invalid stage.")
            row = operations.generate_job_sheet(
                stage,
                data.get("cut_length_inches"),
                request.user,
                zip_end_type=data.get("zip_end_type") or JobWorkJobSheet.ZIP_END_NONE,
            )
            return Response(JobWorkJobSheetSerializer(row, context={"request": request}).data)

        if resource == "bills":
            worker = JobWorker.objects.filter(company=company, pk=data.get("worker")).first()
            if not worker:
                raise DRFValidationError("Invalid worker.")
            row = operations.make_bill(
                company,
                worker,
                data.get("receipt_ids", []),
                request.user,
                data.get("bill_date") or timezone.localdate(),
                data.get("remarks", ""),
                gst_percent=data.get("gst_percent", 0),
                tds_percent=data.get("tds_percent", 0),
            )
            return Response(JobWorkBillSerializer(row, context={"request": request}).data, status=http.HTTP_201_CREATED)

        raise DRFValidationError("Unknown job work resource.")


class JobWorkOperationDetailView(CompanyScopedAPIView):
    """GET /api/jobwork/operations/<resource>/<int:pk>/ — Single operational record (for print & detail views)."""

    permission_classes = [JobWorkPermission]
    permission_map = {"get": PERM_VIEW}

    def get(self, request, resource, pk):
        company = self.get_company()
        qs, serializer = _operation_queryset(company, resource)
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
                )
            else:
                row = operations.cancel_bill(company, pk, request.user, data.get("reason", ""))
            return Response(JobWorkBillSerializer(row, context={"request": request}).data)

        raise DRFValidationError("Unknown operation action.")

