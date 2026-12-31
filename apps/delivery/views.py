from django.db import transaction
from django.db.models import Q, Sum, F
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.services import auto_assign_financial_year
from apps.core.pagination import BasePagination
from .models import (
    PackingBox, PackingBoxItem,
    CustomerDeliveryChallan, CustomerDCItem,
    JobWorkChallan, JobWorkItem,
    JobWorkReceipt,
)
from .serializers import (
    PackingBoxSerializer, PackingBoxMinimalSerializer, PackingBoxItemSerializer,
    CustomerDeliveryChallanSerializer, CustomerDeliveryChallanWriteSerializer,
    CustomerDCItemSerializer,
    JobWorkChallanSerializer, JobWorkChallanWriteSerializer,
    JobWorkReceiptSerializer,
)
from .models import CustomerDCItem


def _company(request):
    return request.company


def _err(e):
    if isinstance(e, DRFValidationError):
        detail = e.detail
        if isinstance(detail, list):
            return str(detail[0])
        return str(detail)
    return str(e)


# ─────────────────────────────────────────────────────────────
# PackingBox ViewSet  (unchanged)
# ─────────────────────────────────────────────────────────────
class PackingBoxViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination
    serializer_class   = PackingBoxSerializer

    def get_queryset(self):
        qs = PackingBox.objects.filter(
            company=_company(self.request)
        ).select_related("warehouse", "department", "category", "packed_by").prefetch_related("items")

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(box_number__icontains=search) |
                Q(barcode__icontains=search) |
                Q(items__product__name__icontains=search) |
                Q(items__product__product_code__icontains=search)
            ).distinct()
        status_filter = self.request.query_params.get("status")
        if status_filter:
            statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
            qs = qs.filter(status__in=statuses) if len(statuses) > 1 else qs.filter(status=statuses[0])
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        department_id = self.request.query_params.get("department")
        if department_id:
            qs = qs.filter(department_id=department_id)
        category_id = self.request.query_params.get("category")
        if category_id:
            qs = qs.filter(category_id=category_id)
        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
        item_search = self.request.query_params.get("item_search")
        if item_search:
            try:
                product_id = int(item_search)
                qs = qs.filter(items__product_id=product_id).distinct()
            except ValueError:
                qs = qs.filter(
                    Q(items__product__name__icontains=item_search) |
                    Q(items__product__product_code__icontains=item_search)
                ).distinct()
        return qs.order_by("-created_at")

    def perform_create(self, serializer):
        serializer.save(company=_company(self.request), created_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="minimal")
    def minimal(self, request):
        qs = PackingBox.objects.filter(
            company=_company(request), is_deleted=False
        ).select_related("warehouse")
        status_filter = request.query_params.get("status")
        if status_filter:
            statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
            qs = qs.filter(status__in=statuses) if len(statuses) > 1 else qs.filter(status=statuses[0])
        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        return Response(PackingBoxMinimalSerializer(qs.order_by("box_number"), many=True).data)

    @action(detail=True, methods=["post"], url_path="pack")
    def pack(self, request, pk=None):
        from apps.inventory.models import Stock
        box = self.get_object()
        if box.status != "open":
            return Response({"detail": "Box is not open."}, status=status.HTTP_400_BAD_REQUEST)
        if not box.items.exists():
            return Response({"detail": "Box has no items."}, status=status.HTTP_400_BAD_REQUEST)

        errors = []
        for item in box.items.select_related("product", "uom"):
            try:
                stock = Stock.objects.get(
                    company=box.company, warehouse=box.warehouse,
                    product=item.product, uom=item.uom,
                )
                available = stock.quantity
            except Stock.DoesNotExist:
                available = 0
            if available < item.quantity:
                errors.append(
                    f"{item.product.name}: need {item.quantity} {item.uom.code}, "
                    f"available {available} {item.uom.code}"
                )
        if errors:
            return Response(
                {"detail": "Insufficient stock – " + "; ".join(errors)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        PackingBox.objects.filter(pk=box.pk).update(
            status="packed", packed_by=request.user, packed_at=timezone.now()
        )
        box.refresh_from_db()
        return Response(PackingBoxSerializer(box).data)


# ─────────────────────────────────────────────────────────────
# Box Items (for CDC auto-populate)
# ─────────────────────────────────────────────────────────────
class BoxItemsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            box = PackingBox.objects.get(pk=pk, company=_company(request))
        except PackingBox.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        items = box.items.select_related("product", "uom").all()
        return Response(PackingBoxItemSerializer(items, many=True).data)


# ─────────────────────────────────────────────────────────────
# Customer Delivery Challan ViewSet
# ─────────────────────────────────────────────────────────────
class CustomerDeliveryChallanViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return CustomerDeliveryChallanWriteSerializer
        return CustomerDeliveryChallanSerializer

    def get_queryset(self):
        from apps.core.client_access import require_client_details_access

        company = _company(self.request)
        require_client_details_access(self.request, company)
        qs = CustomerDeliveryChallan.objects.filter(
            company=company
        ).select_related(
            "warehouse", "department", "customer", "delivery_address",
            "created_by", "dispatched_by", "sales_invoice"
        ).prefetch_related("items__product", "items__uom", "items__packing_box")

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(dc_number__icontains=search) | Q(customer_name__icontains=search)
            )
        status_filter = self.request.query_params.get("status")
        if status_filter:
            statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
            qs = qs.filter(status__in=statuses) if len(statuses) > 1 else qs.filter(status=statuses[0])
        no_invoice = self.request.query_params.get("no_invoice")
        if no_invoice in ("1", "true"):
            qs = qs.filter(sales_invoice__isnull=True)
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        customer_id = self.request.query_params.get("customer")
        if customer_id:
            qs = qs.filter(customer_id=customer_id)
        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(dc_date__gte=date_from)
        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(dc_date__lte=date_to)
        product_group_id = self.request.query_params.get("product_group")
        if product_group_id:
            qs = qs.filter(
                Q(items__product__category_id=product_group_id) |
                Q(items__product__category__parent_id=product_group_id)
            ).distinct()
        item_type = self.request.query_params.get("item_type")
        if item_type:
            qs = qs.filter(items__product__product_type=item_type).distinct()
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(items__product_id=product_id).distinct()
        return qs.order_by("-dc_date", "-id")

    def perform_create(self, serializer):
        company = _company(self.request)
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    def perform_update(self, serializer):
        if serializer.instance.status != "draft":
            raise DRFValidationError({"detail": "Only Pre-Delivery (draft) challans can be edited."})
        serializer.save(updated_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.status != "draft":
            raise DRFValidationError({"detail": "Only Pre-Delivery (draft) challans can be deleted."})
        instance.delete()

    @action(detail=False, methods=["post"], url_path="save-as-delivery")
    def save_as_delivery(self, request):
        """Create a CDC and immediately dispatch it (Save As Delivery)."""
        serializer = CustomerDeliveryChallanWriteSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            challan = serializer.save(created_by=request.user)
            auto_assign_financial_year(challan, _company(request))
            if challan.financial_year and challan.financial_year.is_closed:
                challan.soft_delete(user=request.user)
                raise PermissionDenied("Cannot create transactions in a closed financial year.")
            challan.save(update_fields=["financial_year"])
            try:
                challan.dispatch(user=request.user)
            except Exception as e:
                raise DRFValidationError({"detail": _err(e)})
        challan.refresh_from_db()
        return Response(
            CustomerDeliveryChallanSerializer(challan).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request, pk=None):
        challan = self.get_object()
        if challan.status != "draft":
            return Response({"detail": "Only draft challans can be confirmed."}, status=400)
        CustomerDeliveryChallan.all_objects.filter(pk=challan.pk).update(status="confirmed")
        challan.refresh_from_db()
        return Response(CustomerDeliveryChallanSerializer(challan).data)

    @action(detail=True, methods=["post"], url_path="dispatch")
    def dispatch_challan(self, request, pk=None):
        challan = self.get_object()
        try:
            challan.dispatch(user=request.user)
        except Exception as e:
            return Response({"detail": _err(e)}, status=status.HTTP_400_BAD_REQUEST)
        challan.refresh_from_db()
        return Response(CustomerDeliveryChallanSerializer(challan).data)

    @action(detail=False, methods=["post"], url_path="bulk-dispatch")
    def bulk_dispatch(self, request):
        """Dispatch multiple draft CDCs atomically."""
        company = _company(request)
        ids = request.data.get("ids", [])
        if not ids:
            return Response({"detail": "No IDs provided."}, status=400)

        with transaction.atomic():
            challans = list(
                CustomerDeliveryChallan.objects.filter(company=company, pk__in=ids)
            )
            found_ids = {c.pk for c in challans}
            missing = [i for i in ids if i not in found_ids]
            if missing:
                return Response({"detail": f"Challans not found: {missing}"}, status=400)

            not_draft = [c.dc_number for c in challans if c.status != "draft"]
            if not_draft:
                return Response(
                    {"detail": f"These challans are not in draft status: {', '.join(not_draft)}"},
                    status=400,
                )

            for challan in challans:
                try:
                    challan.dispatch(user=request.user)
                except Exception as e:
                    raise DRFValidationError(
                        {"detail": f"{challan.dc_number}: {_err(e)}"}
                    )
            for challan in challans:
                challan.refresh_from_db()

        return Response(
            CustomerDeliveryChallanSerializer(challans, many=True).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="mark-delivered")
    def mark_delivered(self, request, pk=None):
        challan = self.get_object()
        if challan.status != "dispatched":
            return Response({"detail": "Only dispatched challans can be marked delivered."}, status=400)
        CustomerDeliveryChallan.all_objects.filter(pk=challan.pk).update(
            status="delivered", delivered_at=timezone.now()
        )
        box_ids = list(
            challan.items.exclude(packing_box=None)
            .values_list("packing_box_id", flat=True).distinct()
        )
        if box_ids:
            PackingBox.objects.filter(pk__in=box_ids).update(status="delivered")
        challan.refresh_from_db()
        return Response(CustomerDeliveryChallanSerializer(challan).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        challan = self.get_object()
        if challan.status in ("dispatched", "delivered"):
            return Response({"detail": "Cannot cancel a dispatched or delivered challan."}, status=400)
        CustomerDeliveryChallan.all_objects.filter(pk=challan.pk).update(status="cancelled")
        challan.refresh_from_db()
        return Response(CustomerDeliveryChallanSerializer(challan).data)

    @action(detail=True, methods=["post"], url_path="convert-to-invoice")
    def convert_to_invoice(self, request, pk=None):
        challan = self.get_object()
        try:
            invoice = challan.convert_to_invoice(user=request.user)
        except Exception as e:
            return Response({"detail": _err(e)}, status=status.HTTP_400_BAD_REQUEST)
        from apps.sales.serializers import SalesInvoiceSerializer
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


# ─────────────────────────────────────────────────────────────
# Sales Pipeline Summary  (Pre-Delivery / Delivery / Invoice)
# ─────────────────────────────────────────────────────────────
class SalesPipelineSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = _company(request)

        def _uom_totals(qs, qty_field="dc_quantity"):
            rows = (
                qs.values("uom__code")
                .annotate(total=Sum(qty_field))
                .values("uom__code", "total")
            )
            return [{"uom_code": r["uom__code"], "total_qty": str(r["total"] or 0)} for r in rows]

        # Pre-delivery: draft CDCs
        pre_items = CustomerDCItem.objects.filter(challan__company=company, challan__status="draft")
        pre_count = CustomerDeliveryChallan.objects.filter(company=company, status="draft").count()

        # Delivery: dispatched + delivered CDCs
        del_items = CustomerDCItem.objects.filter(
            challan__company=company, challan__status__in=["dispatched", "delivered"]
        )
        del_count = CustomerDeliveryChallan.objects.filter(
            company=company, status__in=["dispatched", "delivered"]
        ).count()

        # Sales Invoices (import here to avoid circular)
        from apps.sales.models import SalesInvoice, SalesInvoiceItem
        inv_items = SalesInvoiceItem.objects.filter(
            sales_invoice__company=company,
            sales_invoice__status__in=["confirmed", "posted"],
        )
        inv_count = SalesInvoice.objects.filter(
            company=company, status__in=["confirmed", "posted"]
        ).count()

        return Response({
            "pre_delivery": {
                "count": pre_count,
                "item_count": pre_items.count(),
                "qty_by_uom": _uom_totals(pre_items),
            },
            "delivery": {
                "count": del_count,
                "item_count": del_items.count(),
                "qty_by_uom": _uom_totals(del_items),
            },
            "sales_invoice": {
                "count": inv_count,
                "item_count": inv_items.count(),
                "qty_by_uom": _uom_totals(inv_items, qty_field="quantity"),
            },
        })


# ─────────────────────────────────────────────────────────────
# Job Work Challan ViewSet
# ─────────────────────────────────────────────────────────────
class JobWorkChallanViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return JobWorkChallanWriteSerializer
        return JobWorkChallanSerializer

    def get_queryset(self):
        qs = JobWorkChallan.objects.filter(
            company=_company(self.request)
        ).select_related(
            "warehouse", "department", "supplier", "sent_by",
            "job_work_order", "job_work_assignment__worker",
        ).prefetch_related("items__product", "items__uom")

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(dc_number__icontains=search)
                | Q(supplier__name__icontains=search)
                | Q(job_work_order__order_number__icontains=search)
            )
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        warehouse_id = self.request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        supplier_id = self.request.query_params.get("supplier")
        if supplier_id:
            qs = qs.filter(supplier_id=supplier_id)
        jwo_id = self.request.query_params.get("job_work_order")
        if jwo_id:
            qs = qs.filter(job_work_order_id=jwo_id)
        jwa_id = self.request.query_params.get("job_work_assignment")
        if jwa_id:
            qs = qs.filter(job_work_assignment_id=jwa_id)
        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(dc_date__gte=date_from)
        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(dc_date__lte=date_to)
        return qs.order_by("-dc_date", "-id")

    def perform_create(self, serializer):
        company = _company(self.request)
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=True, methods=["post"], url_path="send")
    def send_challan(self, request, pk=None):
        challan = self.get_object()
        try:
            challan.send(user=request.user)
        except Exception as e:
            return Response({"detail": _err(e)}, status=status.HTTP_400_BAD_REQUEST)
        challan.refresh_from_db()
        return Response(JobWorkChallanSerializer(challan).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        challan = self.get_object()
        if challan.status != "draft":
            return Response({"detail": "Only draft challans can be cancelled."}, status=400)
        JobWorkChallan.all_objects.filter(pk=challan.pk).update(status="cancelled")
        challan.refresh_from_db()
        return Response(JobWorkChallanSerializer(challan).data)


# ─────────────────────────────────────────────────────────────
# Job Work Receipt ViewSet
# ─────────────────────────────────────────────────────────────
class JobWorkReceiptViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination
    serializer_class   = JobWorkReceiptSerializer
    http_method_names  = ["get", "post", "head", "options"]  # receipts are immutable

    def get_queryset(self):
        qs = JobWorkReceipt.objects.filter(
            company=_company(self.request)
        ).select_related("challan").prefetch_related(
            "items__job_work_item__product", "items__job_work_item__uom"
        )
        challan_id = self.request.query_params.get("challan")
        if challan_id:
            qs = qs.filter(challan_id=challan_id)
        return qs.order_by("-receipt_date", "-id")

    def perform_create(self, serializer):
        company = _company(self.request)
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])


# ─────────────────────────────────────────────────────────────
# Stock Availability (used by packing-box form per-item)
# ─────────────────────────────────────────────────────────────
class DeliveryDashboardSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import (
            Count, Sum, F, OuterRef, Subquery, Value,
            DecimalField, ExpressionWrapper,
        )
        from django.db.models.functions import Coalesce

        company = _company(request)
        _dec = DecimalField(max_digits=15, decimal_places=4)

        # Total qty already dispatched/delivered per box
        dispatched_subq = (
            CustomerDCItem.objects
            .filter(
                packing_box_id=OuterRef("pk"),
                challan__status__in=["dispatched", "delivered"],
                challan__is_deleted=False,
            )
            .values("packing_box_id")
            .annotate(total=Sum("dc_quantity"))
            .values("total")
        )

        # Boxes with balance: open/packed always qualify; dispatched only when packed_qty > dispatched_qty
        balance_boxes = (
            PackingBox.all_objects
            .filter(company=company, is_deleted=False, status__in=["open", "packed", "dispatched"])
            .annotate(
                total_packed=Coalesce(Sum("items__quantity"), Value(0, output_field=_dec)),
                total_dispatched=Coalesce(
                    Subquery(dispatched_subq, output_field=_dec),
                    Value(0, output_field=_dec),
                ),
            )
            .filter(total_packed__gt=F("total_dispatched"))
        )

        # Count + total balance qty in one query
        packing_agg = (
            balance_boxes
            .annotate(
                balance=ExpressionWrapper(
                    F("total_packed") - F("total_dispatched"), output_field=_dec
                )
            )
            .aggregate(box_count=Count("pk"), total_balance=Sum("balance"))
        )
        box_count    = packing_agg["box_count"]   or 0
        total_balance = packing_agg["total_balance"] or 0

        # Item lines across balance boxes
        box_ids    = list(balance_boxes.values_list("pk", flat=True))
        item_count = (
            PackingBoxItem.objects
            .filter(packing_box_id__in=box_ids)
            .aggregate(n=Count("id"))["n"] or 0
        )

        # UOM-wise total qty across balance box items
        uom_qty_rows = (
            PackingBoxItem.objects
            .filter(packing_box_id__in=box_ids)
            .values("uom__code", "uom__name")
            .annotate(total=Sum("quantity"))
            .order_by("uom__name")
        )
        qty_by_uom = [
            {"uom_code": r["uom__code"], "uom_name": r["uom__name"], "qty": str(r["total"])}
            for r in uom_qty_rows
        ]

        # Per-status counts for active packing statuses
        status_rows = (
            PackingBox.all_objects
            .filter(company=company, is_deleted=False, status__in=["open", "packed", "partial_dispatch"])
            .values("status")
            .annotate(count=Count("pk"))
        )
        status_map = {row["status"]: row["count"] for row in status_rows}
        packed_box_count = sum(status_map.values())

        # CDC counts
        cdc_qs = CustomerDeliveryChallan.objects.filter(company=company, is_deleted=False)
        draft_count              = cdc_qs.filter(status="draft").count()
        confirmed_count          = cdc_qs.filter(status__in=["confirmed", "dispatched", "delivered"]).count()
        confirmed_not_dispatched = cdc_qs.filter(status="confirmed").count()

        return Response({
            "packing": {
                "box_count":        box_count,
                "item_count":       item_count,
                "total_qty":        str(total_balance),
                "qty_by_uom":       qty_by_uom,
                "packed_box_count": packed_box_count,
                "status_counts": {
                    "open":             status_map.get("open", 0),
                    "packed":           status_map.get("packed", 0),
                    "partial_dispatch": status_map.get("partial_dispatch", 0),
                },
            },
            "cdc": {
                "draft":                    draft_count,
                "confirmed":                confirmed_count,
                "confirmed_not_dispatched": confirmed_not_dispatched,
            },
        })


class InventoryBrowseView(APIView):
    """
    GET /api/delivery/inventory-browse/
    Paginated available warehouse stock filtered by user's department access.
    Supports: ?warehouse=&department=&category=&search=&page=&page_size=
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.inventory.models import Stock, EmployeeDepartmentAccess, Department
        company = _company(request)
        user    = request.user

        # Determine warehouses the user can access via dept permissions
        allowed_dept_ids = list(
            EmployeeDepartmentAccess.objects.filter(
                user=user, company=company, can_view=True
            ).values_list("department_id", flat=True)
        )

        qs = (
            Stock.objects
            .filter(company=company, quantity__gt=0)
            .select_related("product", "product__category", "warehouse", "uom")
        )

        # Restrict to user's accessible warehouses only when dept permissions exist
        if allowed_dept_ids:
            accessible_wh_ids = list(
                Department.objects.filter(id__in=allowed_dept_ids)
                .values_list("warehouse_id", flat=True).distinct()
            )
            qs = qs.filter(warehouse_id__in=accessible_wh_ids)

        warehouse_id = request.query_params.get("warehouse")
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)

        department_id = request.query_params.get("department")
        if department_id:
            # When dept filter is applied, switch to DepartmentStock
            from apps.inventory.models import DepartmentStock
            dept_qs = (
                DepartmentStock.objects
                .filter(company=company, department_id=department_id, quantity__gt=0)
                .select_related("product", "product__category", "warehouse", "department", "uom")
            )
            if warehouse_id:
                dept_qs = dept_qs.filter(warehouse_id=warehouse_id)
            category_id = request.query_params.get("category")
            if category_id:
                dept_qs = dept_qs.filter(product__category_id=category_id)
            search = request.query_params.get("search", "").strip()
            if search:
                dept_qs = dept_qs.filter(
                    Q(product__name__icontains=search) | Q(product__product_code__icontains=search)
                )
            dept_qs = dept_qs.order_by("product__name", "uom__code")
            from apps.core.pagination import BasePagination
            paginator = BasePagination()
            page = paginator.paginate_queryset(dept_qs, request)
            data = [
                {
                    "stock_id": s.id,
                    "source": "department",
                    "product": s.product_id,
                    "product_name": s.product.name,
                    "product_code": s.product.product_code,
                    "category": getattr(s.product.category, "id", None),
                    "category_name": getattr(s.product.category, "name", None),
                    "warehouse": s.warehouse_id,
                    "warehouse_name": s.warehouse.name if s.warehouse else None,
                    "department": s.department_id,
                    "department_name": s.department.name,
                    "available": str(s.quantity),
                    "uom": s.uom_id,
                    "uom_code": s.uom.code,
                }
                for s in page
            ]
            return paginator.get_paginated_response(data)

        category_id = request.query_params.get("category")
        if category_id:
            qs = qs.filter(product__category_id=category_id)

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(product__name__icontains=search) | Q(product__product_code__icontains=search)
            )

        qs = qs.order_by("product__name", "warehouse__name", "uom__code")
        from apps.core.pagination import BasePagination
        paginator = BasePagination()
        page = paginator.paginate_queryset(qs, request)
        data = [
            {
                "stock_id": s.id,
                "source": "warehouse",
                "product": s.product_id,
                "product_name": s.product.name,
                "product_code": s.product.product_code,
                "category": getattr(s.product.category, "id", None),
                "category_name": getattr(s.product.category, "name", None),
                "warehouse": s.warehouse_id,
                "warehouse_name": s.warehouse.name,
                "department": None,
                "department_name": None,
                "available": str(s.quantity),
                "uom": s.uom_id,
                "uom_code": s.uom.code,
            }
            for s in page
        ]
        return paginator.get_paginated_response(data)


class CreditCheckView(APIView):
    """
    GET /api/delivery/credit-check/?customer=1&amount=5000
    Validates customer credit limit before dispatching delivery.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from decimal import Decimal
        from apps.customers.models import Customer
        company     = _company(request)
        customer_id = request.query_params.get("customer")
        raw_amount  = request.query_params.get("amount", "0") or "0"
        try:
            doc_amount = Decimal(raw_amount)
        except Exception:
            doc_amount = Decimal("0")

        if not customer_id:
            return Response({"error": "customer parameter is required"}, status=400)
        try:
            customer = Customer.objects.get(pk=customer_id, company=company)
        except Customer.DoesNotExist:
            return Response({"error": "Customer not found"}, status=404)

        credit_limit = customer.credit_limit or Decimal("0")
        outstanding  = Decimal("0")
        try:
            outstanding = Decimal(str(customer.ledger.current_balance))
        except Exception:
            pass

        available_credit = credit_limit - outstanding

        if credit_limit <= 0:
            return Response({
                "allowed": False,
                "reason": "Customer has no credit limit configured. Contact your administrator to set a credit limit.",
                "credit_limit": str(credit_limit),
                "outstanding": str(outstanding),
                "doc_amount": str(doc_amount),
                "available_credit": str(available_credit),
            })

        if outstanding + doc_amount > credit_limit:
            return Response({
                "allowed": False,
                "reason": (
                    f"Credit limit exceeded. "
                    f"Limit: ₹{credit_limit:,.2f}, "
                    f"Outstanding: ₹{outstanding:,.2f}, "
                    f"This document: ₹{doc_amount:,.2f}."
                ),
                "credit_limit": str(credit_limit),
                "outstanding": str(outstanding),
                "doc_amount": str(doc_amount),
                "available_credit": str(available_credit),
            })

        return Response({
            "allowed": True,
            "reason": "",
            "credit_limit": str(credit_limit),
            "outstanding": str(outstanding),
            "doc_amount": str(doc_amount),
            "available_credit": str(available_credit),
        })


class StockAvailabilityView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.inventory.models import Stock
        company      = _company(request)
        warehouse_id = request.query_params.get("warehouse")
        product_id   = request.query_params.get("product")
        uom_id       = request.query_params.get("uom")

        if not all([warehouse_id, product_id, uom_id]):
            return Response({"available": "0", "uom_code": ""})

        try:
            stock = Stock.objects.select_related("uom").get(
                company=company, warehouse_id=warehouse_id,
                product_id=product_id, uom_id=uom_id,
            )
            return Response({"available": str(stock.quantity), "uom_code": stock.uom.code})
        except Stock.DoesNotExist:
            from apps.product.models import UnitOfMeasure
            try:
                uom_code = UnitOfMeasure.objects.get(pk=uom_id).code
            except UnitOfMeasure.DoesNotExist:
                uom_code = ""
            return Response({"available": "0", "uom_code": uom_code})


class StockAvailabilityAllView(APIView):
    """Return available stock for all UOMs for a given warehouse + product."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.inventory.models import Stock
        company      = _company(request)
        warehouse_id = request.query_params.get("warehouse")
        product_id   = request.query_params.get("product")

        if not all([warehouse_id, product_id]):
            return Response([])

        stocks = (
            Stock.objects
            .filter(company=company, warehouse_id=warehouse_id, product_id=product_id, quantity__gt=0)
            .select_related("uom")
            .order_by("uom__code")
        )
        return Response([
            {"uom_id": s.uom_id, "uom_code": s.uom.code, "available": str(s.quantity)}
            for s in stocks
        ])
