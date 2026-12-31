# inventory/views.py
from decimal import Decimal
from django.db import transaction
from django.db.models import (
    Sum, Count, Q, F, ExpressionWrapper, DecimalField,
    Value, CharField, OuterRef, Subquery, Min,
)
from django.utils import timezone
from rest_framework import viewsets, status, mixins
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.services import auto_assign_financial_year
from apps.core.pagination import BasePagination as StandardResultsSetPagination
from rest_framework.exceptions import PermissionDenied
from apps.inventory.models import (
    Warehouse, Department, EmployeeDepartmentAccess,
    Stock, DepartmentStock, GRNEntry,
    StockTransfer, StockTransferItem, StockLedgerEntry,
    StockOpening,
)
from apps.inventory.serializers import (
    WarehouseSerializer, WarehouseMinimalSerializer,
    DepartmentSerializer, DepartmentMinimalSerializer,
    EmployeeDepartmentAccessSerializer,
    StockSerializer, DepartmentStockSerializer,
    GRNEntrySerializer,
    StockTransferSerializer, StockTransferItemSerializer,
    StockLedgerSerializer,
    StockOpeningSerializer,
)
from apps.inventory.services.permission_service import DepartmentPermissionService


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _company(request):
    return request.company


# ─────────────────────────────────────────────────────────────
# Warehouse ViewSet
# ─────────────────────────────────────────────────────────────
class WarehouseViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = WarehouseSerializer

    def get_queryset(self):
        qs = Warehouse.objects.filter(company=_company(self.request)).annotate(
            department_count=Count("departments", filter=Q(departments__is_deleted=False))
        )
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(code__icontains=search)
                | Q(phone__icontains=search)
                | Q(address__icontains=search)
                | Q(location__icontains=search)
            )
        wh_type = (self.request.query_params.get("warehouse_type") or "").strip().lower()
        if wh_type in (Warehouse.TYPE_INTERNAL, Warehouse.TYPE_EXTERNAL, Warehouse.TYPE_BOTH):
            qs = qs.filter(warehouse_type=wh_type)
        mode = (self.request.query_params.get("mode") or "").strip().lower()
        if mode in (Warehouse.TYPE_INTERNAL, Warehouse.TYPE_EXTERNAL):
            strict = qs.filter(warehouse_type=mode)
            qs = strict if strict.exists() else qs.filter(warehouse_type__in=[mode, Warehouse.TYPE_BOTH])
        return qs.order_by("name")

    def perform_create(self, serializer):
        serializer.save(company=_company(self.request), created_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="minimal")
    def minimal(self, request):
        qs = Warehouse.objects.filter(company=_company(request), is_active=True, is_deleted=False)
        wh_type = (request.query_params.get("warehouse_type") or "").strip().lower()
        if wh_type in (Warehouse.TYPE_INTERNAL, Warehouse.TYPE_EXTERNAL, Warehouse.TYPE_BOTH):
            qs = qs.filter(warehouse_type=wh_type)
        mode = (request.query_params.get("mode") or "").strip().lower()
        if mode in (Warehouse.TYPE_INTERNAL, Warehouse.TYPE_EXTERNAL):
            strict = qs.filter(warehouse_type=mode).order_by("name")
            if strict.exists():
                return Response(WarehouseMinimalSerializer(strict, many=True).data)
            # Fallback to 'both' only when the company has not set up any dedicated warehouses for this mode yet
            fallback = qs.filter(warehouse_type=Warehouse.TYPE_BOTH).order_by("name")
            return Response(WarehouseMinimalSerializer(fallback, many=True).data)
        return Response(WarehouseMinimalSerializer(qs.order_by("warehouse_type", "name"), many=True).data)

    @action(detail=True, methods=["get"], url_path="stock-summary")
    def stock_summary(self, request, pk=None):
        warehouse = self.get_object()
        stock = (
            Stock.objects
            .filter(company=_company(request), warehouse=warehouse)
            .select_related("product", "uom")
            .order_by("product__name")
        )
        return Response(StockSerializer(stock, many=True).data)


# ─────────────────────────────────────────────────────────────
# Department ViewSet
# ─────────────────────────────────────────────────────────────
class DepartmentViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = DepartmentSerializer

    def get_queryset(self):
        qs = Department.objects.filter(company=_company(self.request)).select_related("warehouse")
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        return qs.order_by("warehouse__name", "name")

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["request"] = self.request
        return ctx

    def perform_create(self, serializer):
        serializer.save(company=_company(self.request), created_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="minimal")
    def minimal(self, request):
        qs = Department.objects.filter(company=_company(request), is_active=True, is_deleted=False)
        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        return Response(DepartmentMinimalSerializer(qs, many=True).data)

    @action(detail=True, methods=["get"], url_path="stock")
    def dept_stock(self, request, pk=None):
        dept = self.get_object()
        DepartmentPermissionService.assert_department_permission(
            request.user, dept, "can_view"
        )
        stock = (
            DepartmentStock.objects
            .filter(company=_company(request), department=dept)
            .select_related("product", "uom", "warehouse")
        )
        return Response(DepartmentStockSerializer(stock, many=True).data)


# ─────────────────────────────────────────────────────────────
# Employee Department Access ViewSet
# ─────────────────────────────────────────────────────────────
class EmployeeDepartmentAccessViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = EmployeeDepartmentAccessSerializer

    def get_queryset(self):
        qs = (
            EmployeeDepartmentAccess.objects
            .filter(company=_company(self.request))
            .select_related("user", "department", "department__warehouse")
        )
        user_id = self.request.query_params.get("user")
        if user_id:
            qs = qs.filter(user_id=user_id)
        dept_id = self.request.query_params.get("department")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(department__warehouse_id=warehouse_id)
        return qs.order_by("user__username", "department__name")

    def perform_create(self, serializer):
        serializer.save(
            company=_company(self.request),
            granted_by=self.request.user,
        )

    @action(detail=False, methods=["get"], url_path="my-departments")
    def my_departments(self, request):
        """Returns departments the current user can access."""
        depts = DepartmentPermissionService.get_accessible_departments(
            request.user, _company(request)
        )
        return Response(DepartmentMinimalSerializer(depts, many=True).data)


# ─────────────────────────────────────────────────────────────
# Stock Transfer ViewSet  (warehouse-mediated only)
# ─────────────────────────────────────────────────────────────
class StockTransferViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = StockTransferSerializer

    def get_queryset(self):
        qs = (
            StockTransfer.objects
            .filter(company=_company(self.request))
            .select_related("warehouse", "from_department", "to_department")
            .prefetch_related("items__product", "items__uom")
        )
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = self.request.query_params.get("department")
        if dept_id:
            qs = qs.filter(Q(from_department_id=dept_id) | Q(to_department_id=dept_id))
        t_type = self.request.query_params.get("transfer_type")
        if t_type:
            qs = qs.filter(transfer_type=t_type)
        stat = self.request.query_params.get("status")
        if stat:
            qs = qs.filter(status=stat)
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(transfer_date__gte=date_from)
        if date_to:
            qs = qs.filter(transfer_date__lte=date_to)
        # Restrict non-superusers to their departments
        if not self.request.user.is_superuser:
            accessible_ids = (
                EmployeeDepartmentAccess.objects
                .filter(user=self.request.user, company=_company(self.request), can_view=True)
                .values_list("department_id", flat=True)
            )
            qs = qs.filter(
                Q(from_department_id__in=accessible_ids) |
                Q(to_department_id__in=accessible_ids)
            )
        return qs.order_by("-transfer_date", "-id")

    def perform_create(self, serializer):
        dept = (
            serializer.validated_data.get("from_department") or
            serializer.validated_data.get("to_department")
        )
        if dept:
            DepartmentPermissionService.assert_department_permission(
                self.request.user, dept, "can_create"
            )
        company = _company(self.request)
        instance = serializer.save(company=company, created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=["post"], url_path="execute")
    def execute_transfer(self, request, pk=None):
        """Execute a pending transfer atomically."""
        transfer = self.get_object()
        if transfer.status != "pending":
            return Response(
                {"detail": f"Cannot execute a transfer with status '{transfer.status}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dept = transfer.from_department or transfer.to_department
        if dept:
            DepartmentPermissionService.assert_department_permission(
                request.user, dept, "can_create"
            )
        try:
            transfer.execute(user=request.user)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(StockTransferSerializer(transfer).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel_transfer(self, request, pk=None):
        transfer = self.get_object()
        if transfer.status != "pending":
            return Response(
                {"detail": "Only pending transfers can be cancelled."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        StockTransfer.all_objects.filter(pk=transfer.pk).update(status="cancelled")
        transfer.refresh_from_db()
        return Response(StockTransferSerializer(transfer).data)


# ─────────────────────────────────────────────────────────────
# Opening Stock ViewSet
# ─────────────────────────────────────────────────────────────
class StockOpeningViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = StockOpeningSerializer

    def get_queryset(self):
        qs = (
            StockOpening.objects
            .filter(company=_company(self.request))
            .select_related("warehouse", "department", "posted_by")
            .prefetch_related("items__product", "items__uom")
        )
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = self.request.query_params.get("department")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        stat = self.request.query_params.get("status")
        if stat:
            qs = qs.filter(status=stat)
        return qs.order_by("-as_of_date", "-id")

    def perform_create(self, serializer):
        company = _company(self.request)
        instance = serializer.save(company=company, created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.status == "posted":
            return Response(
                {"detail": "Posted opening stock cannot be deleted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="post")
    def post_opening(self, request, pk=None):
        opening = self.get_object()
        if opening.status == "posted":
            return Response(
                {"detail": "This opening stock entry is already posted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            opening.post(user=request.user)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        opening.refresh_from_db()
        return Response(StockOpeningSerializer(opening).data)


# ─────────────────────────────────────────────────────────────
# GRN Entry ViewSet  (read-only ledger of GRN inward records)
# ─────────────────────────────────────────────────────────────
class GRNEntryViewSet(
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = GRNEntrySerializer

    def get_queryset(self):
        qs = (
            GRNEntry.objects
            .filter(company=_company(self.request))
            .select_related("product", "uom", "warehouse", "department", "supplier")
        )
        # Department permission filter
        if not self.request.user.is_superuser:
            accessible_ids = (
                EmployeeDepartmentAccess.objects
                .filter(user=self.request.user, company=_company(self.request), can_view=True)
                .values_list("department_id", flat=True)
            )
            qs = qs.filter(Q(department__isnull=True) | Q(department_id__in=accessible_ids))

        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = self.request.query_params.get("department")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(entry_date__gte=date_from)
        if date_to:
            qs = qs.filter(entry_date__lte=date_to)
        return qs.order_by("-entry_date", "-id")


# ─────────────────────────────────────────────────────────────
# Stock Ledger ViewSet
# ─────────────────────────────────────────────────────────────
class StockLedgerViewSet(
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    serializer_class = StockLedgerSerializer

    def get_queryset(self):
        qs = (
            StockLedgerEntry.objects
            .filter(company=_company(self.request))
            .select_related("product", "uom", "warehouse", "department")
        )
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = self.request.query_params.get("department")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        tx_type = self.request.query_params.get("transaction_type")
        if tx_type:
            qs = qs.filter(transaction_type=tx_type)
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(transaction_date__gte=date_from)
        if date_to:
            qs = qs.filter(transaction_date__lte=date_to)
        return qs.order_by("-created_at")


# ─────────────────────────────────────────────────────────────
# REPORTS
# ─────────────────────────────────────────────────────────────

def _get_packing_qty_map(company, warehouse_id=None):
    """Return {(warehouse_id, product_id, uom_id): Decimal} for balance qty in active boxes.

    open/packed boxes: full item quantity.
    dispatched boxes: item.quantity minus dc_quantity already sent to customers (balance only).
    """
    from apps.delivery.models import PackingBoxItem, CustomerDCItem
    from django.db.models.functions import Coalesce

    _dec = DecimalField(max_digits=15, decimal_places=4)

    # Per item-row: total qty already dispatched/delivered to customers
    dispatched_subq = (
        CustomerDCItem.objects
        .filter(
            packing_box_id=OuterRef('packing_box_id'),
            product_id=OuterRef('product_id'),
            uom_id=OuterRef('uom_id'),
            challan__status__in=['dispatched', 'delivered'],
            challan__is_deleted=False,
        )
        .values('packing_box_id', 'product_id', 'uom_id')
        .annotate(total=Sum('dc_quantity'))
        .values('total')
    )

    qs = (
        PackingBoxItem.objects
        .filter(
            packing_box__company=company,
            packing_box__is_deleted=False,
            packing_box__status__in=('open', 'packed', 'dispatched'),
        )
        .annotate(
            dispatched_qty=Coalesce(Subquery(dispatched_subq, output_field=_dec), Value(0, output_field=_dec)),
        )
        .annotate(
            balance=ExpressionWrapper(F('quantity') - F('dispatched_qty'), output_field=_dec),
        )
        .filter(balance__gt=0)
        .values('packing_box__warehouse_id', 'product_id', 'uom_id')
        .annotate(packing_qty=Sum('balance'))
    )
    if warehouse_id:
        qs = qs.filter(packing_box__warehouse_id=warehouse_id)
    return {
        (r['packing_box__warehouse_id'], r['product_id'], r['uom_id']): r['packing_qty']
        for r in qs
    }


def _get_reserved_qty_map(company, warehouse_id=None):
    """Return {(warehouse_id, product_id, uom_id): Decimal} for qty in draft/confirmed CDCs."""
    from apps.delivery.models import CustomerDCItem
    qs = (
        CustomerDCItem.objects
        .filter(
            challan__company=company,
            challan__is_deleted=False,
            challan__status__in=('draft', 'confirmed'),
        )
        .values('challan__warehouse_id', 'product_id', 'uom_id')
        .annotate(reserved_qty=Sum('dc_quantity'))
    )
    if warehouse_id:
        qs = qs.filter(challan__warehouse_id=warehouse_id)
    return {
        (r['challan__warehouse_id'], r['product_id'], r['uom_id']): r['reserved_qty']
        for r in qs
    }


def _get_so_reserved_qty_map(company):
    """Return {(product_id, uom_id): Decimal} for active SO-based stock reservations."""
    from apps.inventory.models import StockReservation
    qs = (
        StockReservation.objects
        .filter(company=company, is_released=False, is_deleted=False)
        .values('product_id', 'uom_id')
        .annotate(total=Sum('reserved_qty'))
    )
    return {(r['product_id'], r['uom_id']): r['total'] for r in qs}


class WarehouseStockSummaryView(APIView):
    """
    Warehouse-wise stock summary.
    GET /api/inventory/reports/warehouse-stock/?warehouse=<id>
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)
        qs = (
            Stock.objects
            .filter(company=company)
            .select_related("product", "warehouse", "uom")
        )
        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        product_id = request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        product_type_filter = request.query_params.get("product_type")
        category_id = request.query_params.get("category")
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        rows = list(qs.values(
            "warehouse__id", "warehouse__name", "warehouse__code",
            "product__id", "product__name", "product__product_code",
            "uom__id", "uom__code",
        ).annotate(total_qty=Sum("quantity")).order_by("warehouse__name", "product__name"))

        packing_map     = _get_packing_qty_map(company, warehouse_id)
        reserved_map    = _get_reserved_qty_map(company, warehouse_id)
        so_reserved_map = _get_so_reserved_qty_map(company)
        for row in rows:
            key    = (row['warehouse__id'], row['product__id'], row['uom__id'])
            so_key = (row['product__id'], row['uom__id'])
            pk_qty    = packing_map.get(key, Decimal('0'))
            rs_qty    = reserved_map.get(key, Decimal('0'))
            so_rs_qty = so_reserved_map.get(so_key, Decimal('0'))
            total     = row['total_qty'] or Decimal('0')
            row['packing_qty']      = str(pk_qty)
            row['cdc_reserved_qty'] = str(rs_qty)
            row['so_reserved_qty']  = str(so_rs_qty)
            row['reserved_qty']     = str(rs_qty + so_rs_qty)
            row['available_qty']    = str(max(total - rs_qty - so_rs_qty, Decimal('0')))
            row['unpacked_qty']     = str(max(total - pk_qty, Decimal('0')))

        return Response(rows)


class DepartmentStockReportView(APIView):
    """
    Department-wise stock report.
    GET /api/inventory/reports/department-stock/?warehouse=<id>&department=<id>
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)
        qs = (
            DepartmentStock.objects
            .filter(company=company)
            .select_related("department", "warehouse", "product", "uom")
        )
        if not request.user.is_superuser:
            accessible_ids = (
                EmployeeDepartmentAccess.objects
                .filter(user=request.user, company=company, can_report=True)
                .values_list("department_id", flat=True)
            )
            qs = qs.filter(department_id__in=accessible_ids)

        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = request.query_params.get("department")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        product_id = request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        product_type_filter = request.query_params.get("product_type")
        category_id = request.query_params.get("category")
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        rows = list(qs.values(
            "warehouse__id", "warehouse__name",
            "department__id", "department__name", "department__code",
            "product__id", "product__name", "product__product_code",
            "uom__id", "uom__code",
        ).annotate(total_qty=Sum("quantity")).order_by("department__name", "product__name"))

        packing_map  = _get_packing_qty_map(company, warehouse_id if warehouse_id else None)
        reserved_map = _get_reserved_qty_map(company, warehouse_id if warehouse_id else None)
        for row in rows:
            key    = (row['warehouse__id'], row['product__id'], row['uom__id'])
            pk_qty = packing_map.get(key, Decimal('0'))
            rs_qty = reserved_map.get(key, Decimal('0'))
            total  = row['total_qty'] or Decimal('0')
            row['packing_qty']  = str(pk_qty)
            row['reserved_qty'] = str(rs_qty)
            row['unpacked_qty'] = str(max(total - pk_qty, Decimal('0')))

        return Response(rows)


class ItemWiseStockReportView(APIView):
    """
    Item-wise consolidated stock (warehouse + dept combined).
    GET /api/inventory/reports/item-stock/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)

        wh_stock = (
            Stock.objects
            .filter(company=company)
            .values("product__id", "product__name", "product__product_code", "uom__code")
            .annotate(warehouse_qty=Sum("quantity"))
        )
        dept_stock = (
            DepartmentStock.objects
            .filter(company=company)
            .values("product__id", "product__name", "product__product_code", "uom__code")
            .annotate(dept_qty=Sum("quantity"))
        )

        # Merge into dict by product id
        result = {}
        for row in wh_stock:
            pid = row["product__id"]
            result[pid] = {
                "product_id": pid,
                "product_name": row["product__name"],
                "product_code": row["product__product_code"],
                "uom": row["uom__code"],
                "warehouse_qty": row["warehouse_qty"] or 0,
                "dept_qty": Decimal("0"),
                "total_qty": row["warehouse_qty"] or 0,
            }
        for row in dept_stock:
            pid = row["product__id"]
            if pid in result:
                result[pid]["dept_qty"] = row["dept_qty"] or 0
                result[pid]["total_qty"] = result[pid]["warehouse_qty"] + (row["dept_qty"] or 0)
            else:
                result[pid] = {
                    "product_id": pid,
                    "product_name": row["product__name"],
                    "product_code": row["product__product_code"],
                    "uom": row["uom__code"],
                    "warehouse_qty": Decimal("0"),
                    "dept_qty": row["dept_qty"] or 0,
                    "total_qty": row["dept_qty"] or 0,
                }

        # Reserved qty per product (sum across all warehouses)
        from apps.delivery.models import CustomerDCItem
        reserved_by_product = {
            r['product_id']: r['total_reserved']
            for r in (
                CustomerDCItem.objects
                .filter(
                    challan__company=company,
                    challan__is_deleted=False,
                    challan__status__in=('draft', 'confirmed'),
                )
                .values('product_id')
                .annotate(total_reserved=Sum('dc_quantity'))
            )
        }
        for pid, row in result.items():
            row['reserved_qty'] = str(reserved_by_product.get(pid, Decimal('0')))

        product_id = request.query_params.get("product")
        if product_id:
            result = {k: v for k, v in result.items() if str(k) == product_id}

        return Response(sorted(result.values(), key=lambda x: x["product_name"]))


class AgingReportView(APIView):
    """
    GRN-based stock aging report (paginated).
    GET /api/inventory/reports/aging/?warehouse=<id>&department=<id>&date_from=&date_to=&product=&page=&page_size=
    Uses GRNEntry (department-level allocation records) so that department filtering
    is accurate — GRNEntry.department reflects where stock was actually allocated,
    whereas GoodsReceiptNote.department is often NULL for warehouse-level receipts.
    Buckets: 0-30 / 31-60 / 61-90 / 90+
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from datetime import timedelta
        from django.db.models import Case, When, IntegerField

        company = _company(request)
        today   = timezone.now().date()

        qs = (
            GRNEntry.objects
            .filter(company=company)
            .select_related("warehouse", "department", "supplier", "product", "uom")
            .order_by("-entry_date", "grn_number")
        )

        warehouse_id        = request.query_params.get("warehouse")
        dept_id             = request.query_params.get("department")
        product_id          = request.query_params.get("product")
        product_type_filter = request.query_params.get("product_type")
        category_id         = request.query_params.get("category")
        date_from           = request.query_params.get("date_from")
        date_to             = request.query_params.get("date_to")

        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        if product_id:
            qs = qs.filter(product_id=product_id)
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)
        if date_from:
            qs = qs.filter(entry_date__gte=date_from)
        if date_to:
            qs = qs.filter(entry_date__lte=date_to)

        # Summary bucket counts across the full (unsliced) queryset
        cutoff_30 = today - timedelta(days=30)
        cutoff_60 = today - timedelta(days=60)
        cutoff_90 = today - timedelta(days=90)
        agg = qs.aggregate(
            b_0_30   =Count(Case(When(entry_date__gte=cutoff_30, then=1), output_field=IntegerField())),
            b_31_60  =Count(Case(When(entry_date__lt=cutoff_30, entry_date__gte=cutoff_60, then=1), output_field=IntegerField())),
            b_61_90  =Count(Case(When(entry_date__lt=cutoff_60, entry_date__gte=cutoff_90, then=1), output_field=IntegerField())),
            b_90_plus=Count(Case(When(entry_date__lt=cutoff_90, then=1), output_field=IntegerField())),
        )
        summary = {
            "0_30":    agg["b_0_30"],
            "31_60":   agg["b_31_60"],
            "61_90":   agg["b_61_90"],
            "90_plus": agg["b_90_plus"],
        }

        paginator = StandardResultsSetPagination()
        page_qs   = paginator.paginate_queryset(qs, request)

        def _row(entry):
            age = (today - entry.entry_date).days
            if age <= 30:
                bucket = "0_30"
            elif age <= 60:
                bucket = "31_60"
            elif age <= 90:
                bucket = "61_90"
            else:
                bucket = "90_plus"
            return {
                "id":              entry.id,
                "grn_number":      entry.grn_number,
                "entry_date":      str(entry.entry_date),
                "age_days":        age,
                "bucket":          bucket,
                "warehouse":       entry.warehouse_id,
                "warehouse_name":  entry.warehouse.name,
                "department":      entry.department_id,
                "department_name": entry.department.name if entry.department_id else None,
                "supplier":        entry.supplier_id,
                "supplier_name":   entry.supplier.name,
                "product":         entry.product_id,
                "product_name":    entry.product.name,
                "product_code":    entry.product.product_code,
                "batch_lot":       entry.batch_lot,
                "qty":             str(entry.qty),
                "net_weight":      str(entry.net_weight) if entry.net_weight is not None else None,
                "uom":             entry.uom_id,
                "uom_code":        entry.uom.code,
                "grn_price":       str(entry.grn_price) if entry.grn_price is not None else None,
                "total_value":     str(entry.total_value) if entry.total_value is not None else None,
            }

        resp = paginator.get_paginated_response([_row(e) for e in page_qs])
        resp.data["summary"] = summary
        return resp


class StockLedgerReportView(APIView):
    """
    Running balance stock ledger for a product × warehouse.
    GET /api/inventory/reports/stock-ledger/?product=<id>&warehouse=<id>
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)
        product_id = request.query_params.get("product")
        warehouse_id = request.query_params.get("warehouse")
        dept_id = request.query_params.get("department")

        qs = (
            StockLedgerEntry.objects
            .filter(company=company)
            .select_related("product", "uom", "warehouse", "department")
            .order_by("transaction_date", "id")
        )
        if product_id:
            qs = qs.filter(product_id=product_id)
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        if dept_id:
            qs = qs.filter(department_id=dept_id)

        date_from = request.query_params.get("date_from")
        date_to = request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(transaction_date__gte=date_from)
        if date_to:
            qs = qs.filter(transaction_date__lte=date_to)
        product_type_filter = request.query_params.get("product_type")
        category_id = request.query_params.get("category")
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        running_balance = Decimal("0")
        rows = []
        for entry in qs:
            running_balance += (entry.quantity_in or 0) - (entry.quantity_out or 0)
            rows.append({
                "id":               entry.id,
                "transaction_type": entry.transaction_type,
                "reference":        entry.reference,
                "transaction_date": entry.transaction_date,
                "warehouse":        entry.warehouse.name,
                "department":       entry.department.name if entry.department else None,
                "quantity_in":      str(entry.quantity_in),
                "quantity_out":     str(entry.quantity_out),
                "balance":          str(running_balance),
                "uom":              entry.uom.code,
                "batch":            entry.batch,
            })

        return Response({"rows": rows, "closing_balance": str(running_balance)})


class GRNRegisterView(APIView):
    """
    GRN register – all inward records for a date range (paginated).
    GET /api/inventory/reports/grn-register/?date_from=&date_to=&warehouse=&department=&product=&page=&page_size=
    Reads directly from GoodsReceiptNoteItem so it works even when GRNEntry rows are absent.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.purchases.models import GoodsReceiptNoteItem
        from django.utils.timezone import now

        company = _company(request)
        today   = now().date()

        qs = (
            GoodsReceiptNoteItem.objects
            .filter(
                grn__company=company,
                grn__status__in=("received", "invoiced"),
            )
            .select_related(
                "grn", "grn__supplier", "grn__warehouse", "grn__department",
                "product", "uom",
            )
            .order_by("-grn__received_date", "grn__grn_number")
        )

        date_from    = request.query_params.get("date_from")
        date_to      = request.query_params.get("date_to")
        warehouse_id = request.query_params.get("warehouse")
        dept_id      = request.query_params.get("department")
        product_id   = request.query_params.get("product")

        if date_from:
            qs = qs.filter(grn__received_date__gte=date_from)
        if date_to:
            qs = qs.filter(grn__received_date__lte=date_to)
        if warehouse_id:
            qs = qs.filter(grn__warehouse_id=warehouse_id)
        if dept_id:
            qs = qs.filter(grn__department_id=dept_id)
        if product_id:
            qs = qs.filter(product_id=product_id)
        product_type_filter = request.query_params.get("product_type")
        category_id = request.query_params.get("category")
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        paginator = StandardResultsSetPagination()
        page_qs   = paginator.paginate_queryset(qs, request)

        def _row(item):
            grn       = item.grn
            total_val = (item.quantity_received * item.grn_price) if item.grn_price else None
            return {
                "id":              item.id,
                "grn_number":      grn.grn_number,
                "entry_date":      str(grn.received_date),
                "warehouse":       grn.warehouse_id,
                "warehouse_name":  grn.warehouse.name,
                "department":      grn.department_id,
                "department_name": grn.department.name if grn.department_id else None,
                "supplier":        grn.supplier_id,
                "supplier_name":   grn.supplier.name,
                "product":         item.product_id,
                "product_name":    item.product.name,
                "product_code":    item.product.product_code,
                "batch_lot":       item.batch_lot,
                "qty":             str(item.quantity_received),
                "net_weight":      str(item.net_weight) if item.net_weight is not None else None,
                "uom":             item.uom_id,
                "uom_code":        item.uom.code,
                "grn_price":       str(item.grn_price) if item.grn_price is not None else None,
                "total_value":     str(total_val) if total_val is not None else None,
                "age_days":        (today - grn.received_date).days,
            }

        return paginator.get_paginated_response([_row(i) for i in page_qs])


class TransferHistoryView(APIView):
    """
    Transfer history report.
    GET /api/inventory/reports/transfer-history/?warehouse=&department=&date_from=&date_to=
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)
        qs = (
            StockTransfer.objects
            .filter(company=company, status="completed")
            .select_related("warehouse", "from_department", "to_department")
            .prefetch_related("items__product", "items__uom")
        )
        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        dept_id = request.query_params.get("department")
        if dept_id:
            qs = qs.filter(Q(from_department_id=dept_id) | Q(to_department_id=dept_id))
        product_id = request.query_params.get("product")
        if product_id:
            qs = qs.filter(items__product_id=product_id).distinct()
        date_from = request.query_params.get("date_from")
        date_to = request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(transfer_date__gte=date_from)
        if date_to:
            qs = qs.filter(transfer_date__lte=date_to)
        return Response(StockTransferSerializer(qs.order_by("-transfer_date"), many=True).data)


class DeadStockReportView(APIView):
    """
    Dead stock: items with no movement in the past N days (default 90).
    GET /api/inventory/reports/dead-stock/?days=90&warehouse=
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)
        days = int(request.query_params.get("days", 90))
        cutoff = timezone.now().date() - timezone.timedelta(days=days)

        # Products that had any ledger movement after cutoff
        active_products = (
            StockLedgerEntry.objects
            .filter(company=company, transaction_date__gte=cutoff)
            .values_list("product_id", flat=True)
            .distinct()
        )
        qs = (
            Stock.objects
            .filter(company=company, quantity__gt=0)
            .exclude(product_id__in=active_products)
            .select_related("product", "warehouse", "uom")
        )
        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        product_id = request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        product_type_filter = request.query_params.get("product_type")
        category_id = request.query_params.get("category")
        if product_type_filter:
            qs = qs.filter(product__product_type=product_type_filter)
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        sorted_qs    = list(qs.order_by("warehouse__name", "product__name"))
        packing_map  = _get_packing_qty_map(company, warehouse_id if warehouse_id else None)
        reserved_map = _get_reserved_qty_map(company, warehouse_id if warehouse_id else None)
        data = []
        for s in sorted_qs:
            key    = (s.warehouse_id, s.product_id, s.uom_id)
            pk_qty = packing_map.get(key, Decimal('0'))
            rs_qty = reserved_map.get(key, Decimal('0'))
            data.append({
                "product_id":   s.product_id,
                "product_name": s.product.name,
                "product_code": s.product.product_code,
                "warehouse":    s.warehouse.name,
                "quantity":     str(s.quantity),
                "packing_qty":  str(pk_qty),
                "reserved_qty": str(rs_qty),
                "unpacked_qty": str(max(s.quantity - pk_qty, Decimal('0'))),
                "uom":          s.uom.code,
            })
        return Response({"dead_stock_threshold_days": days, "rows": data})


# ─────────────────────────────────────────────────────────────
# Advanced Stock Report helpers
# ─────────────────────────────────────────────────────────────
def _aging_bucket(age_days):
    if age_days is None:
        return None
    if age_days <= 30:
        return "0_30"
    if age_days <= 60:
        return "31_60"
    if age_days <= 90:
        return "61_90"
    return "90_plus"


def _build_advanced_stock_data(request):
    """
    Core logic shared by AdvancedStockReportView and AdvancedStockExportView.
    Returns (items_list, grand_qty, grand_value).
    """
    from datetime import date as date_cls
    company = _company(request)
    today = timezone.now().date()

    product_id    = request.query_params.get("product")
    category_id   = request.query_params.get("category")
    product_type  = request.query_params.get("product_type")
    warehouse_id  = request.query_params.get("warehouse")
    dept_id       = request.query_params.get("department")
    date_from     = request.query_params.get("date_from")
    date_to       = request.query_params.get("date_to")
    age_below     = request.query_params.get("age_below")
    age_above     = request.query_params.get("age_above")
    stock_gt_zero = request.query_params.get("stock_gt_zero", "0") == "1"
    include_zero  = request.query_params.get("include_zero", "1") == "1"

    # Permission gate
    if not request.user.is_superuser:
        accessible_dept_ids = set(
            EmployeeDepartmentAccess.objects
            .filter(user=request.user, company=company, can_report=True)
            .values_list("department_id", flat=True)
        )
    else:
        accessible_dept_ids = None

    # GRN aggregates: oldest entry date + weighted-avg price inputs
    grn_base = GRNEntry.objects.filter(company=company, qty__gt=0)
    if date_from:
        grn_base = grn_base.filter(entry_date__gte=date_from)
    if date_to:
        grn_base = grn_base.filter(entry_date__lte=date_to)
    if product_id:
        grn_base = grn_base.filter(product_id=product_id)
    if category_id:
        grn_base = grn_base.filter(product__category_id=category_id)
    if product_type:
        grn_base = grn_base.filter(product__product_type=product_type)
    if warehouse_id:
        grn_base = grn_base.filter(warehouse_id=warehouse_id)

    dept_grn = {}
    for row in (
        grn_base.filter(department__isnull=False)
        .values("product_id", "department_id")
        .annotate(
            total_qty_grn=Sum("qty"),
            total_value_grn=Sum("total_value"),
            oldest_date=Min("entry_date"),
        )
    ):
        dept_grn[(row["product_id"], row["department_id"])] = row

    wh_grn = {}
    for row in (
        grn_base.filter(department__isnull=True)
        .values("product_id", "warehouse_id")
        .annotate(
            total_qty_grn=Sum("qty"),
            total_value_grn=Sum("total_value"),
            oldest_date=Min("entry_date"),
        )
    ):
        wh_grn[(row["product_id"], row["warehouse_id"])] = row

    # Department stock
    ds_qs = (
        DepartmentStock.objects
        .filter(company=company)
        .select_related(
            "product", "product__category", "uom",
            "department", "department__warehouse", "warehouse",
        )
    )
    if product_id:
        ds_qs = ds_qs.filter(product_id=product_id)
    if category_id:
        ds_qs = ds_qs.filter(product__category_id=category_id)
    if product_type:
        ds_qs = ds_qs.filter(product__product_type=product_type)
    if warehouse_id:
        ds_qs = ds_qs.filter(warehouse_id=warehouse_id)
    if dept_id:
        ds_qs = ds_qs.filter(department_id=dept_id)
    if stock_gt_zero or not include_zero:
        ds_qs = ds_qs.filter(quantity__gt=0)
    if accessible_dept_ids is not None:
        ds_qs = ds_qs.filter(department_id__in=accessible_dept_ids)

    # Warehouse (unallocated) stock — only when no dept filter active
    wh_qs = None
    if not dept_id:
        wh_qs = (
            Stock.objects
            .filter(company=company)
            .select_related("product", "product__category", "uom", "warehouse")
        )
        if product_id:
            wh_qs = wh_qs.filter(product_id=product_id)
        if category_id:
            wh_qs = wh_qs.filter(product__category_id=category_id)
        if product_type:
            wh_qs = wh_qs.filter(product__product_type=product_type)
        if warehouse_id:
            wh_qs = wh_qs.filter(warehouse_id=warehouse_id)
        if stock_gt_zero or not include_zero:
            wh_qs = wh_qs.filter(quantity__gt=0)

    # Build hierarchical items_map
    items_map = {}

    def _ensure_item(prod, uom_code):
        if prod.id not in items_map:
            items_map[prod.id] = {
                "item_id":     prod.id,
                "item_name":   prod.name,
                "item_code":   prod.product_code,
                "category":    prod.category.name if prod.category else None,
                "item_type":   prod.product_type,
                "uom_code":    uom_code,
                "total_qty":   Decimal("0"),
                "total_value": Decimal("0"),
                "departments": [],
            }
        return items_map[prod.id]

    def _dept_row(loc_type, dept_obj, wh_obj, qty, grn_info):
        oldest_date = grn_info.get("oldest_date")
        age_days = (today - oldest_date).days if oldest_date else None
        gqty = grn_info.get("total_qty_grn") or Decimal("0")
        gval = grn_info.get("total_value_grn") or Decimal("0")
        avg_price = (gval / gqty) if gqty > 0 else None
        value = (qty * avg_price) if avg_price else Decimal("0")
        return {
            "location_type":     loc_type,
            "dept_id":           dept_obj.id if dept_obj else None,
            "dept_name":         dept_obj.name if dept_obj else None,
            "dept_code":         dept_obj.code if dept_obj else None,
            "warehouse_id":      wh_obj.id if wh_obj else None,
            "warehouse_name":    wh_obj.name if wh_obj else None,
            "qty":               qty,
            "avg_price":         avg_price,
            "value":             value,
            "oldest_entry_date": oldest_date.isoformat() if oldest_date else None,
            "age_days":          age_days,
            "aging_bucket":      _aging_bucket(age_days),
        }, value

    for ds in ds_qs:
        item = _ensure_item(ds.product, ds.uom.code)
        effective_wh = ds.warehouse or (ds.department.warehouse if ds.department else None)
        row, val = _dept_row(
            "department",
            ds.department,
            effective_wh,
            ds.quantity,
            dept_grn.get((ds.product_id, ds.department_id), {}),
        )
        item["departments"].append(row)
        item["total_qty"] += ds.quantity
        item["total_value"] += val

    if wh_qs is not None:
        for ws in wh_qs:
            item = _ensure_item(ws.product, ws.uom.code)
            row, val = _dept_row(
                "warehouse",
                None,
                ws.warehouse,
                ws.quantity,
                wh_grn.get((ws.product_id, ws.warehouse_id), {}),
            )
            item["departments"].append(row)
            item["total_qty"] += ws.quantity
            item["total_value"] += val

    items_list = list(items_map.values())

    if stock_gt_zero:
        items_list = [i for i in items_list if i["total_qty"] > 0]

    # Age filter at item level (use max age_days across locations)
    if age_above or age_below:
        filtered = []
        for item in items_list:
            ages = [d["age_days"] for d in item["departments"] if d["age_days"] is not None]
            if not ages:
                continue
            max_age = max(ages)
            if age_above and max_age < int(age_above):
                continue
            if age_below and max_age > int(age_below):
                continue
            filtered.append(item)
        items_list = filtered

    # Compute per-item aging summary and serialize decimals
    for item in items_list:
        summary = {"0_30": 0, "31_60": 0, "61_90": 0, "90_plus": 0}
        oldest = None
        for d in item["departments"]:
            b = d.get("aging_bucket")
            if b and b in summary:
                summary[b] += 1
            od = d.get("oldest_entry_date")
            if od and (oldest is None or od < oldest):
                oldest = od
        item["aging_summary"] = summary
        item["oldest_entry_date"] = oldest
        if oldest:
            od_date = date_cls.fromisoformat(oldest)
            item["age_days"] = (today - od_date).days
        else:
            item["age_days"] = None
        item["aging_bucket"] = _aging_bucket(item["age_days"])
        # Serialize Decimal to string
        item["total_qty"] = str(item["total_qty"])
        item["total_value"] = str(item["total_value"])
        for d in item["departments"]:
            d["qty"] = str(d["qty"])
            d["value"] = str(d["value"]) if d["value"] is not None else "0"
            d["avg_price"] = str(d["avg_price"]) if d["avg_price"] else None

    items_list.sort(key=lambda x: x["item_name"])

    grand_qty = sum(Decimal(i["total_qty"]) for i in items_list)
    grand_val = sum(Decimal(i["total_value"]) for i in items_list)
    return items_list, grand_qty, grand_val


class AdvancedStockReportView(APIView):
    """
    Advanced Item × Department stock report (hierarchical).
    GET /api/inventory/reports/advanced-stock/
    Params: product, category, warehouse, department, date_from, date_to,
            age_below, age_above, stock_gt_zero (1/0), include_zero (1/0),
            search, page, page_size
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        items_list, grand_qty, grand_val = _build_advanced_stock_data(request)

        # Server-side search filter
        search = request.query_params.get("search", "").strip().lower()
        if search:
            items_list = [
                i for i in items_list
                if search in i["item_name"].lower() or search in i["item_code"].lower()
            ]
            grand_qty = sum(Decimal(i["total_qty"]) for i in items_list)
            grand_val = sum(Decimal(i["total_value"]) for i in items_list)

        count = len(items_list)

        # Pagination
        try:
            page = max(1, int(request.query_params.get("page", 1)))
            page_size = min(200, max(1, int(request.query_params.get("page_size", 25))))
        except (ValueError, TypeError):
            page = 1
            page_size = 25

        start = (page - 1) * page_size
        page_items = items_list[start:start + page_size]

        return Response({
            "grand_total_qty":   str(grand_qty),
            "grand_total_value": str(grand_val),
            "count":             count,
            "total_items":       count,
            "items":             page_items,
        })


class AdvancedStockExportView(APIView):
    """
    Export Advanced Stock Report as Excel or CSV.
    GET /api/inventory/reports/advanced-stock/export/?format=excel|csv&<same filters>
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        import csv as csv_mod
        import io as io_mod
        from django.http import HttpResponse
        from apps.purchases.service.tally_export_service import ExcelBuilder

        items_list, grand_qty, grand_val = _build_advanced_stock_data(request)
        fmt = request.query_params.get("format", "excel")

        HEADERS = [
            "Item Code", "Item Name", "Category", "UOM",
            "Location Type", "Warehouse", "Department",
            "Qty", "Avg Price", "Value",
            "Oldest Entry Date", "Age Days", "Aging Bucket",
            "Item Total Qty", "Item Total Value",
        ]

        if fmt == "csv":
            output = io_mod.StringIO()
            writer = csv_mod.writer(output)
            writer.writerow(HEADERS)
            for item in items_list:
                for d in item["departments"]:
                    writer.writerow([
                        item["item_code"], item["item_name"],
                        item.get("category") or "", item["uom_code"],
                        d["location_type"],
                        d.get("warehouse_name") or "",
                        d.get("dept_name") or "",
                        d["qty"],
                        d.get("avg_price") or "",
                        d["value"],
                        d.get("oldest_entry_date") or "",
                        d.get("age_days") if d.get("age_days") is not None else "",
                        d.get("aging_bucket") or "",
                        item["total_qty"],
                        item["total_value"],
                    ])
            # Grand total row
            writer.writerow(
                ["", "GRAND TOTAL", "", "", "", "", "", "", "", "",
                 "", "", "", str(grand_qty), str(grand_val)]
            )
            resp = HttpResponse(output.getvalue(), content_type="text/csv")
            resp["Content-Disposition"] = 'attachment; filename="advanced_stock_report.csv"'
            return resp

        # Excel
        excel = ExcelBuilder(sheet_name="Advanced Stock")
        excel.add_row(HEADERS)
        for item in items_list:
            for d in item["departments"]:
                excel.add_row([
                    item["item_code"], item["item_name"],
                    item.get("category") or "", item["uom_code"],
                    d["location_type"],
                    d.get("warehouse_name") or "",
                    d.get("dept_name") or "",
                    excel.fmt(d["qty"]),
                    excel.fmt(d.get("avg_price") or 0),
                    excel.fmt(d["value"]),
                    d.get("oldest_entry_date") or "",
                    d.get("age_days") if d.get("age_days") is not None else "",
                    d.get("aging_bucket") or "",
                    excel.fmt(item["total_qty"]),
                    excel.fmt(item["total_value"]),
                ])
        # Grand total row
        excel.add_row(
            ["", "GRAND TOTAL", "", "", "", "", "", "", "", "",
             "", "", "", excel.fmt(str(grand_qty)), excel.fmt(str(grand_val))]
        )
        excel.format_column_two_decimals(["H", "I", "J", "N", "O"])
        output = excel.save()
        resp = HttpResponse(
            output.read(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = 'attachment; filename="advanced_stock_report.xlsx"'
        return resp


class InventoryDashboardSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from datetime import date, timedelta

        company = _company(request)
        today = date.today()
        cutoff = today - timedelta(days=100)

        # Resolve all warehouse IDs that belong to this company.
        # Filtering via warehouse__company is more reliable than filtering by
        # the direct `company` FK on Stock/DepartmentStock because Stock's
        # get_or_create lookup key is (product, warehouse, uom) without
        # company, so some rows may carry the wrong company FK.
        company_warehouse_ids = list(
            Warehouse.objects.filter(company=company).values_list("id", flat=True)
        )

        # Combine DepartmentStock (primary) + unallocated warehouse Stock.
        # After GRN → dept transfers, Stock.quantity drops to 0 while
        # DepartmentStock holds all inventory — must query both.
        dept_stock_by_product: dict = {}
        for r in (
            DepartmentStock.objects
            .filter(warehouse_id__in=company_warehouse_ids, quantity__gt=0)
            .values("product_id", "quantity")
        ):
            pid = r["product_id"]
            dept_stock_by_product[pid] = dept_stock_by_product.get(pid, Decimal("0")) + r["quantity"]

        wh_stock_by_product: dict = {}
        for r in (
            Stock.objects
            .filter(warehouse_id__in=company_warehouse_ids, quantity__gt=0)
            .values("product_id", "quantity")
        ):
            pid = r["product_id"]
            wh_stock_by_product[pid] = wh_stock_by_product.get(pid, Decimal("0")) + r["quantity"]

        stock_by_product: dict = {}
        for pid, qty in dept_stock_by_product.items():
            stock_by_product[pid] = stock_by_product.get(pid, Decimal("0")) + qty
        for pid, qty in wh_stock_by_product.items():
            stock_by_product[pid] = stock_by_product.get(pid, Decimal("0")) + qty

        if not stock_by_product:
            transfer_counts_empty = (
                StockTransfer.objects.filter(company=company)
                .values("status")
                .annotate(count=Count("id"))
            )
            transfer_map_empty = {row["status"]: row["count"] for row in transfer_counts_empty}
            return Response({
                "stock_in_hand_value": "0.00",
                "stock_item_count": 0,
                "old_stock_value": "0.00",
                "old_stock_item_count": 0,
                "warehouse_stock_qty": "0.0000",
                "warehouse_stock_value": "0.00",
                "warehouse_stock_item_count": 0,
                "department_stock_qty": "0.0000",
                "department_stock_value": "0.00",
                "department_stock_item_count": 0,
                "transfers": {
                    "pending": transfer_map_empty.get("pending", 0),
                    "completed": transfer_map_empty.get("completed", 0),
                    "cancelled": transfer_map_empty.get("cancelled", 0),
                    "total": sum(transfer_map_empty.values()),
                },
            })

        in_stock_ids = list(stock_by_product.keys())
        item_count = len(in_stock_ids)

        # WAC from approved/verified PurchaseInvoiceItem rates.
        from apps.purchases.models import PurchaseInvoiceItem
        invoice_agg = (
            PurchaseInvoiceItem.objects
            .filter(
                product_id__in=in_stock_ids,
                purchase_invoice__company=company,
                purchase_invoice__status__in=("verified", "approved"),
            )
            .values("product_id")
            .annotate(
                total_val=Sum(F("quantity") * F("rate"), output_field=DecimalField()),
                total_qty=Sum("quantity"),
            )
        )
        avg_price: dict = {}
        for row in invoice_agg:
            if row["total_qty"] and row["total_qty"] > 0 and row["total_val"] and row["total_val"] > 0:
                avg_price[row["product_id"]] = row["total_val"] / row["total_qty"]

        stock_value = sum(
            stock_by_product[pid] * avg_price.get(pid, Decimal("0"))
            for pid in in_stock_ids
        )

        # Old stock (> 100 days) — FIFO: cap old received qty at current stock
        old_grn = (
            GRNEntry.objects
            .filter(
                warehouse_id__in=company_warehouse_ids,
                product_id__in=in_stock_ids,
                entry_date__lte=cutoff,
            )
            .values("product_id")
            .annotate(old_received=Sum("qty"))
        )
        old_received_map = {r["product_id"]: r["old_received"] or Decimal("0") for r in old_grn}

        old_product_ids = []
        old_stock_value = Decimal("0")
        for pid in in_stock_ids:
            old_qty = old_received_map.get(pid, Decimal("0"))
            if old_qty <= 0:
                continue
            old_on_hand = min(stock_by_product[pid], old_qty)
            if old_on_hand <= 0:
                continue
            old_product_ids.append(pid)
            old_stock_value += old_on_hand * avg_price.get(pid, Decimal("0"))

        warehouse_stock_qty = sum(wh_stock_by_product.values())
        department_stock_qty = sum(dept_stock_by_product.values())
        warehouse_stock_value = sum(
            wh_stock_by_product[pid] * avg_price.get(pid, Decimal("0"))
            for pid in wh_stock_by_product
        )
        department_stock_value = sum(
            dept_stock_by_product[pid] * avg_price.get(pid, Decimal("0"))
            for pid in dept_stock_by_product
        )

        transfer_counts = (
            StockTransfer.objects.filter(company=company)
            .values("status")
            .annotate(count=Count("id"))
        )
        transfer_map = {row["status"]: row["count"] for row in transfer_counts}

        return Response({
            "stock_in_hand_value": str(round(stock_value, 2)),
            "stock_item_count": item_count,
            "old_stock_value": str(round(old_stock_value, 2)),
            "old_stock_item_count": len(old_product_ids),
            "warehouse_stock_qty": str(round(warehouse_stock_qty, 4)),
            "warehouse_stock_value": str(round(warehouse_stock_value, 2)),
            "warehouse_stock_item_count": len(wh_stock_by_product),
            "department_stock_qty": str(round(department_stock_qty, 4)),
            "department_stock_value": str(round(department_stock_value, 2)),
            "department_stock_item_count": len(dept_stock_by_product),
            "transfers": {
                "pending": transfer_map.get("pending", 0),
                "completed": transfer_map.get("completed", 0),
                "cancelled": transfer_map.get("cancelled", 0),
                "total": sum(transfer_map.values()),
            },
        })


class PackingStockReportView(APIView):
    """
    Stock report split into:
      overall  – all warehouse stock with packing_qty / unpacked_qty breakdown
      packing  – items currently sitting in open/packed packing boxes (not yet dispatched)
      unpacked – warehouse stock that is NOT committed to any box
    GET /api/inventory/reports/packing-stock/?warehouse=<id>
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.delivery.models import PackingBoxItem, CustomerDCItem
        from django.db.models.functions import Coalesce
        company = _company(request)
        warehouse_id = request.query_params.get("warehouse")

        # ── Items in open/packed/dispatched boxes with balance qty ──
        _dec = DecimalField(max_digits=15, decimal_places=4)

        dispatched_subq = (
            CustomerDCItem.objects
            .filter(
                packing_box_id=OuterRef('packing_box_id'),
                product_id=OuterRef('product_id'),
                uom_id=OuterRef('uom_id'),
                challan__status__in=['dispatched', 'delivered'],
                challan__is_deleted=False,
            )
            .values('packing_box_id', 'product_id', 'uom_id')
            .annotate(total=Sum('dc_quantity'))
            .values('total')
        )

        box_agg_qs = (
            PackingBoxItem.objects
            .filter(
                packing_box__company=company,
                packing_box__is_deleted=False,
                packing_box__status__in=('open', 'packed', 'dispatched'),
            )
            .annotate(
                dispatched_qty=Coalesce(Subquery(dispatched_subq, output_field=_dec), Value(0, output_field=_dec)),
            )
            .annotate(
                balance=ExpressionWrapper(F('quantity') - F('dispatched_qty'), output_field=_dec),
            )
            .filter(balance__gt=0)
        )
        if warehouse_id:
            box_agg_qs = box_agg_qs.filter(packing_box__warehouse_id=warehouse_id)

        box_agg = box_agg_qs.values(
            'packing_box__warehouse_id',
            'packing_box__warehouse__name',
            'product_id',
            'product__name',
            'product__product_code',
            'uom_id',
            'uom__code',
        ).annotate(quantity=Sum('balance'))

        packing_map: dict = {}
        packing_rows = []
        for r in box_agg:
            key = (r['packing_box__warehouse_id'], r['product_id'], r['uom_id'])
            packing_map[key] = r['quantity']
            packing_rows.append({
                'product_id':    r['product_id'],
                'product_code':  r['product__product_code'],
                'product_name':  r['product__name'],
                'warehouse_name': r['packing_box__warehouse__name'],
                'uom_code':      r['uom__code'],
                'quantity':      str(r['quantity']),
            })
        packing_rows.sort(key=lambda x: (x['warehouse_name'], x['product_name']))

        # ── Warehouse stock (overall + unpacked) ──────────────────────────
        wh_qs = (
            Stock.objects
            .filter(company=company)
            .select_related('product', 'warehouse', 'uom')
        )
        if warehouse_id:
            wh_qs = wh_qs.filter(warehouse_id=warehouse_id)

        reserved_map = _get_reserved_qty_map(company, warehouse_id)

        overall = []
        unpacked = []
        for s in wh_qs.order_by('warehouse__name', 'product__name'):
            key     = (s.warehouse_id, s.product_id, s.uom_id)
            pk_qty  = packing_map.get(key, Decimal('0'))
            rs_qty  = reserved_map.get(key, Decimal('0'))
            avail   = max(s.quantity - pk_qty, Decimal('0'))
            row = {
                'product_id':    s.product_id,
                'product_code':  s.product.product_code,
                'product_name':  s.product.name,
                'warehouse_name': s.warehouse.name,
                'uom_code':      s.uom.code,
                'quantity':      str(s.quantity),
                'packing_qty':   str(pk_qty),
                'reserved_qty':  str(rs_qty),
                'unpacked_qty':  str(avail),
            }
            overall.append(row)
            if avail > 0:
                unpacked.append({
                    'product_id':    s.product_id,
                    'product_code':  s.product.product_code,
                    'product_name':  s.product.name,
                    'warehouse_name': s.warehouse.name,
                    'uom_code':      s.uom.code,
                    'quantity':      str(avail),
                })

        return Response({
            'overall':  overall,
            'packing':  packing_rows,
            'unpacked': unpacked,
        })


class LowStockReportView(APIView):
    """
    GET /api/inventory/reports/low-stock/
    Returns products whose total warehouse stock is below the configured
    minimum stock level (ProductMinimumStock).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = getattr(request, 'company', None)
        if not company:
            return Response([])

        from apps.product.models import ProductMinimumStock

        min_stocks = (
            ProductMinimumStock.objects
            .filter(product__company=company)
            .select_related('product', 'uom')
        )

        result = []
        for ms in min_stocks:
            current = (
                Stock.objects
                .filter(company=company, product=ms.product, uom=ms.uom)
                .aggregate(total=Sum('quantity'))['total']
            ) or Decimal('0')

            if current < ms.quantity:
                result.append({
                    'product':       ms.product_id,
                    'product_name':  ms.product.name,
                    'product_code':  ms.product.product_code,
                    'uom':           ms.uom_id,
                    'uom_name':      ms.uom.name,
                    'uom_code':      ms.uom.code,
                    'minimum_stock': str(ms.quantity),
                    'current_stock': str(current),
                    'shortage':      str(ms.quantity - current),
                })

        return Response(result)
