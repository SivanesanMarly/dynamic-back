from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.services import auto_assign_financial_year
from apps.core.client_access import require_client_details_access
from apps.core.pagination import BasePagination
from .models import CustomerItemRate, SalesInvoice, SalesInvoiceItem, SalesInvoiceCharge, SalesOrder, ProformaInvoice, ProformaInvoiceItem, ProformaInvoiceCharge
from .serializers import (
    CustomerItemRateSerializer,
    SalesInvoiceSerializer,
    SalesInvoiceWriteSerializer,
    UpdateInvoiceSerializer,
    SalesOrderSerializer,
    SalesOrderWriteSerializer,
    ApproveOrderSerializer,
    RejectOrderSerializer,
    ProformaInvoiceSerializer,
    ProformaInvoiceWriteSerializer,
    CustomerApprovalNotesSerializer,
)
from .services.procurement import generate_procurement, create_po_from_source, preview_po_from_source, preview_po_from_pi_bom, create_po_from_pi_bom
from .services.proforma_email_service import ProformaEmailService


def _company(request):
    return getattr(request, "company", None)


# ─────────────────────────────────────────────────────────────
# Customer Item Rate ViewSet
# ─────────────────────────────────────────────────────────────
class CustomerItemRateViewSet(viewsets.ModelViewSet):
    serializer_class    = CustomerItemRateSerializer
    permission_classes  = [IsAuthenticated]
    pagination_class    = BasePagination
    filter_backends     = [filters.OrderingFilter]
    ordering_fields     = ["effective_from", "customer__name", "product__name"]

    def get_queryset(self):
        company = _company(self.request)
        if not company:
            raise PermissionDenied("Company not specified.")
        require_client_details_access(self.request, company)
        qs = CustomerItemRate.objects.filter(company=company).select_related(
            "customer", "product", "uom"
        )
        customer_id = self.request.query_params.get("customer")
        product_id  = self.request.query_params.get("product")
        search      = self.request.query_params.get("search")
        active_only = self.request.query_params.get("active_only")

        if customer_id:
            qs = qs.filter(customer_id=customer_id)
        if product_id:
            qs = qs.filter(product_id=product_id)
        if search:
            qs = qs.filter(
                Q(customer__name__icontains=search) |
                Q(product__name__icontains=search) |
                Q(product__product_code__icontains=search)
            )
        if active_only == "true":
            today = timezone.now().date()
            qs = qs.filter(
                effective_from__lte=today
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            )
        return qs

    @action(detail=False, methods=["get"], url_path="active-rate")
    def active_rate(self, request):
        """
        GET /api/sales/customer-item-rates/active-rate/
            ?customer=<id>&product=<id>&uom=<id>&date=<YYYY-MM-DD>

        Returns the active rate from the rate master, or falls back to the
        product's selling_price. The caller uses the `source` field to show
        the rate origin in the UI.
        """
        company     = _company(request)
        require_client_details_access(request, company)
        customer_id = request.query_params.get("customer")
        product_id  = request.query_params.get("product")
        uom_id      = request.query_params.get("uom")
        date_str    = request.query_params.get("date")

        if not all([customer_id, product_id, uom_id]):
            return Response(
                {"detail": "customer, product and uom are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if date_str:
            try:
                from datetime import date
                on_date = date.fromisoformat(date_str)
            except ValueError:
                return Response({"detail": "Invalid date format. Use YYYY-MM-DD."}, status=400)
        else:
            on_date = timezone.now().date()

        rate_obj = CustomerItemRate.get_active_rate(
            company=company,
            customer_id=customer_id,
            product_id=product_id,
            uom_id=uom_id,
            on_date=on_date,
        )

        if rate_obj:
            return Response({
                "rate":    str(rate_obj.rate),
                "rate_id": rate_obj.pk,
                "source":  "customer_rate",
            })

        # Fallback: product's default selling price
        from apps.product.models import Product
        try:
            product = Product.objects.get(pk=product_id, company=company)
            return Response({
                "rate":   str(product.selling_price),
                "rate_id": None,
                "source": "product_default",
            })
        except Product.DoesNotExist:
            return Response({"rate": "0.0000", "rate_id": None, "source": "product_default"})


# ─────────────────────────────────────────────────────────────
# Sales Invoice ViewSet
# ─────────────────────────────────────────────────────────────
class SalesInvoiceViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination

    def get_queryset(self):
        company = _company(self.request)
        if not company:
            raise PermissionDenied("Company not specified.")
        require_client_details_access(self.request, company)

        qs = SalesInvoice.objects.filter(company=company).select_related(
            "customer", "posted_by", "cancelled_by"
        ).prefetch_related("items__product", "items__uom")

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(invoice_number__icontains=search) |
                Q(customer_name__icontains=search) |
                Q(customer__name__icontains=search)
            )

        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)

        customer_id = self.request.query_params.get("customer")
        if customer_id:
            qs = qs.filter(customer_id=customer_id)

        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(invoice_date__gte=date_from)

        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(invoice_date__lte=date_to)

        return qs.order_by("-invoice_date", "-id")

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return SalesInvoiceWriteSerializer
        return SalesInvoiceSerializer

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

    # ── Status transitions ──────────────────────────────────
    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice.confirm(user=request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice.refresh_from_db()
        return Response(SalesInvoiceSerializer(invoice).data)

    @action(detail=True, methods=["post"], url_path="post")
    def post_invoice(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice.post(user=request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice.refresh_from_db()
        return Response(SalesInvoiceSerializer(invoice).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice.cancel(user=request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice.refresh_from_db()
        return Response(SalesInvoiceSerializer(invoice).data)

    @action(detail=True, methods=["patch"], url_path="update-invoice")
    def update_invoice(self, request, pk=None):
        """
        PATCH /api/sales/invoices/{id}/update-invoice/
        Allows updating limited fields only:
          - Header: remarks
          - Item level: num_boxes, customer_product_code, customer_po_number
        Does NOT allow editing quantity, rate, tax, discount, or amounts.
        """
        invoice = self.get_object()
        ser = UpdateInvoiceSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        if "remarks" in ser.validated_data:
            SalesInvoice.objects.filter(pk=invoice.pk).update(
                remarks=ser.validated_data["remarks"],
                updated_by=request.user,
            )

        for item_data in ser.validated_data.get("items", []):
            item_id = item_data.get("id")
            if not item_id:
                continue
            SalesInvoiceItem.objects.filter(
                pk=item_id, sales_invoice=invoice
            ).update(
                num_boxes=item_data.get("num_boxes", 0),
                customer_product_code=item_data.get("customer_product_code", ""),
                customer_po_number=item_data.get("customer_po_number", ""),
            )

        invoice.refresh_from_db()
        return Response(SalesInvoiceSerializer(invoice).data)

    # ── Helpers ─────────────────────────────────────────────────
    def _validate_challans(self, cdc_ids, company):
        from apps.delivery.models import CustomerDeliveryChallan
        challans = list(
            CustomerDeliveryChallan.objects.filter(
                id__in=cdc_ids, company=company
            ).prefetch_related("items__product__taxes", "items__uom", "items__packing_box__warehouse")
        )
        if len(challans) != len(cdc_ids):
            raise ValidationError({"detail": "Some delivery challans were not found."})
        customers = {c.customer_id for c in challans}
        if len(customers) > 1:
            raise ValidationError({"detail": "All selected deliveries must belong to the same customer."})
        for cdc in challans:
            if cdc.status not in ("dispatched", "delivered"):
                raise ValidationError({"detail": f"{cdc.dc_number} is not dispatched."})
            if cdc.sales_invoice_id:
                raise ValidationError({"detail": f"{cdc.dc_number} is already invoiced."})
        return challans

    def _resolve_rate(self, company, cdc, item, invoice_date):
        rate_obj = CustomerItemRate.get_active_rate(
            company=company,
            customer_id=cdc.customer_id,
            product_id=item.product_id,
            uom_id=item.uom_id,
            on_date=invoice_date,
        )
        if rate_obj:
            return rate_obj.rate, "customer_rate"
        return item.product.selling_price or 0, "product_default"

    @action(detail=False, methods=["post"], url_path="from-deliveries/preview")
    def from_deliveries_preview(self, request):
        """
        POST /api/sales/sales-invoices/from-deliveries/preview/
        Returns a preview of the planned invoice (no DB write).
        """
        cdc_ids      = request.data.get("cdc_ids", [])
        invoice_date = request.data.get("invoice_date") or timezone.now().date().isoformat()

        if not cdc_ids:
            raise ValidationError({"detail": "cdc_ids is required."})
        company = _company(request)
        if not company:
            raise PermissionDenied("Company not specified.")

        challans = self._validate_challans(cdc_ids, company)
        customer = challans[0].customer

        preview_items = []
        for cdc in challans:
            for item in cdc.items.all():
                rate, rate_source = self._resolve_rate(company, cdc, item, invoice_date)
                preview_items.append({
                    "cdc_item_id":           item.id,
                    "dc_number":             cdc.dc_number,
                    "product":               item.product_id,
                    "product_name":          item.product.name,
                    "product_code":          item.product.product_code,
                    "uom":                   item.uom_id,
                    "uom_code":              item.uom.code,
                    "quantity":              str(item.dc_quantity),
                    "rate":                  str(rate),
                    "rate_source":           rate_source,
                    "taxes":                 list(item.product.taxes.values_list("id", flat=True)),
                    "remarks":               item.remarks,
                    "num_boxes":             item.num_boxes,
                    "customer_product_code": item.customer_product_code,
                    "customer_po_number":    item.customer_po_number,
                    "warehouse":             item.packing_box.warehouse_id if item.packing_box_id else None,
                    "warehouse_name":        item.packing_box.warehouse.name if item.packing_box_id else None,
                })

        return Response({
            "customer":      customer.id,
            "customer_name": customer.name,
            "invoice_date":  invoice_date,
            "items":         preview_items,
        })

    @action(detail=False, methods=["post"], url_path="from-deliveries")
    def from_deliveries(self, request):
        """
        POST /api/sales/sales-invoices/from-deliveries/
        Body: {
            cdc_ids, invoice_date, remarks, discount_amount,
            item_taxes: {"<cdc_item_id>": [tax_id, ...]},
            charges: [{name, charge_type, calculation_type, rate, taxable, taxes}]
        }
        """
        from apps.delivery.models import CustomerDeliveryChallan

        cdc_ids         = request.data.get("cdc_ids", [])
        invoice_date    = request.data.get("invoice_date") or timezone.now().date().isoformat()
        remarks         = request.data.get("remarks", "")
        discount_amount = request.data.get("discount_amount", "0")
        round_off       = request.data.get("round_off", "0")
        item_taxes_map  = {str(k): v for k, v in (request.data.get("item_taxes") or {}).items()}
        charges_data    = request.data.get("charges") or []

        if not cdc_ids:
            raise ValidationError({"detail": "cdc_ids is required."})
        company = _company(request)
        if not company:
            raise PermissionDenied("Company not specified.")

        challans = self._validate_challans(cdc_ids, company)

        with __import__("django.db", fromlist=["transaction"]).transaction.atomic():
            invoice = SalesInvoice.objects.create(
                company=company,
                customer=challans[0].customer,
                invoice_date=invoice_date,
                discount_amount=discount_amount,
                round_off=round_off,
                remarks=remarks,
                created_by=request.user,
            )

            for cdc in challans:
                for item in cdc.items.all():
                    rate, rate_source = self._resolve_rate(company, cdc, item, invoice_date)
                    inv_item = SalesInvoiceItem.objects.create(
                        sales_invoice=invoice,
                        product=item.product,
                        uom=item.uom,
                        quantity=item.dc_quantity,
                        rate=rate,
                        rate_source=rate_source,
                        discount_percent=0,
                        tax_amount=0,
                        remarks=item.remarks,
                        warehouse=item.packing_box.warehouse if item.packing_box_id else None,
                        department=None,
                        num_boxes=item.num_boxes,
                        customer_product_code=item.customer_product_code,
                        customer_po_number=item.customer_po_number,
                    )
                    tax_ids = item_taxes_map.get(str(item.id))
                    if tax_ids is not None:
                        inv_item.taxes.set(tax_ids)
                    else:
                        inv_item.taxes.set(item.product.taxes.all())

                CustomerDeliveryChallan.objects.filter(pk=cdc.pk).update(sales_invoice=invoice)

            for ch in charges_data:
                if not isinstance(ch, dict):
                    continue
                ch = dict(ch)
                charge_taxes = ch.pop("taxes", [])
                charge = SalesInvoiceCharge.objects.create(
                    sales_invoice=invoice,
                    name=ch.get("name", ""),
                    charge_type=ch.get("charge_type", "addition"),
                    calculation_type=ch.get("calculation_type", "fixed"),
                    rate=ch.get("rate", 0),
                    taxable=ch.get("taxable", False),
                )
                if charge_taxes:
                    charge.taxes.set(charge_taxes)

            invoice.recompute_totals()
            invoice.refresh_from_db()

        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


# ─────────────────────────────────────────────────────────────
# Sales Order ViewSet
# ─────────────────────────────────────────────────────────────
class SalesOrderViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination

    def get_queryset(self):
        company = _company(self.request)
        if not company:
            raise PermissionDenied("Company not specified.")
        require_client_details_access(self.request, company)

        qs = SalesOrder.objects.filter(company=company).select_related(
            "customer", "sales_staff", "approved_by", "rejected_by", "created_by"
        ).prefetch_related(
            "items__item", "items__uom", "items__item_variant",
            "taxes", "charges",
        )

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(order_number__icontains=search) |
                Q(customer__name__icontains=search) |
                Q(customer_po_ref__icontains=search)
            )

        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)

        customer_id = self.request.query_params.get("customer")
        if customer_id:
            qs = qs.filter(customer_id=customer_id)

        priority = self.request.query_params.get("priority")
        if priority:
            qs = qs.filter(priority=priority)

        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(order_date__gte=date_from)

        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(order_date__lte=date_to)

        return qs.order_by("-order_date", "-id")

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return SalesOrderWriteSerializer
        return SalesOrderSerializer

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

    # ── Status transitions ──────────────────────────────────
    @action(detail=True, methods=["post"], url_path="submit-for-approval")
    def submit_for_approval(self, request, pk=None):
        order = self.get_object()
        try:
            order.submit_for_approval()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        order = self.get_object()
        ser   = ApproveOrderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            order.approve(user=request.user, remarks=ser.validated_data.get("approval_remarks", ""))
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request, pk=None):
        order = self.get_object()
        ser   = RejectOrderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            order.reject(user=request.user, reason=ser.validated_data["rejection_reason"])
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="mark-processing")
    def mark_processing(self, request, pk=None):
        order = self.get_object()
        try:
            order.mark_processing()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="mark-dispatched")
    def mark_dispatched(self, request, pk=None):
        order = self.get_object()
        try:
            order.mark_dispatched()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="mark-completed")
    def mark_completed(self, request, pk=None):
        order = self.get_object()
        try:
            order.mark_completed()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        order = self.get_object()
        try:
            order.cancel(user=request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        return Response(SalesOrderSerializer(order).data)

    @action(detail=True, methods=["get"], url_path="procurement-preview")
    def procurement_preview_action(self, request, pk=None):
        order = self.get_object()
        company = _company(request)
        try:
            from apps.sales.services.procurement import preview_procurement
            result = preview_procurement(order, company)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="generate-procurement")
    def generate_procurement_action(self, request, pk=None):
        order = self.get_object()
        company = _company(request)
        try:
            result = generate_procurement(order, request.user, company)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="preview-purchase-order")
    def preview_purchase_order(self, request, pk=None):
        order = self.get_object()
        company = _company(request)
        try:
            result = preview_po_from_source(order, 'sales_order', company)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="create-purchase-order")
    def create_purchase_order(self, request, pk=None):
        order = self.get_object()
        company = _company(request)
        try:
            result = create_po_from_source(order, 'sales_order', company, request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="email-proforma")
    def email_proforma(self, request, pk=None):
        order = self.get_object()
        emails = request.data.get("emails", [])
        if isinstance(emails, str):
            emails = [emails]
        emails = [e for e in emails if isinstance(e, str) and e.strip()]
        if not emails:
            return Response({"error": "Recipient email(s) are required."}, status=status.HTTP_400_BAD_REQUEST)
        cc = request.data.get("cc", [])
        if isinstance(cc, str):
            cc = [cc]
        cc = [e for e in cc if isinstance(e, str) and e.strip()]
        note = request.data.get("note", "")
        try:
            ProformaEmailService.send_proforma_email(order=order, recipient_emails=emails, cc=cc, note=note, request=request)
        except Exception as e:
            return Response({"error": f"Failed to send email: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({"success": f"Proforma Invoice sent to {', '.join(emails)}"})

    @action(detail=True, methods=["get"], url_path="proforma-invoices")
    def list_proforma_invoices(self, request, pk=None):
        order = self.get_object()
        pis = ProformaInvoice.objects.filter(
            sales_order=order, company=_company(request)
        ).order_by("-pi_date", "-id")
        return Response(ProformaInvoiceSerializer(pis, many=True).data)

    @action(detail=False, methods=["post"], url_path="bulk-cancel")
    def bulk_cancel(self, request):
        ids = request.data.get("ids", [])
        if not ids:
            return Response({"detail": "No IDs provided."}, status=status.HTTP_400_BAD_REQUEST)
        company = _company(request)
        orders = SalesOrder.objects.filter(company=company, id__in=ids).exclude(
            status__in=["completed", "cancelled"]
        )
        cancelled, skipped = 0, 0
        for order in orders:
            try:
                order.cancel(user=request.user)
                cancelled += 1
            except Exception:
                skipped += 1
        return Response({"cancelled": cancelled, "skipped": skipped})


# ─────────────────────────────────────────────────────────────
# Sales Order Dashboard Summary
# ─────────────────────────────────────────────────────────────
class SalesOrderDashboardSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import Count
        company = getattr(request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified.")
        require_client_details_access(request, company)

        qs = SalesOrder.objects.filter(company=company)

        def _agg(statuses):
            agg = qs.filter(status__in=statuses).aggregate(
                count=Count("id"),
                total_value=Sum("total_amount"),
            )
            return {
                "count": agg["count"] or 0,
                "total_value": str(round(agg["total_value"] or 0, 2)),
            }

        return Response({
            "pending":  _agg(["pending_approval"]),
            "approved": _agg(["approved"]),
        })


# ─────────────────────────────────────────────────────────────
# Proforma Invoice ViewSet
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class   = BasePagination

    def get_queryset(self):
        company = _company(self.request)
        if not company:
            raise PermissionDenied("Company not specified.")
        require_client_details_access(self.request, company)
        qs = ProformaInvoice.objects.filter(company=company).select_related(
            "customer", "sales_order", "created_by"
        ).prefetch_related("items__item", "items__uom", "items__item_variant", "taxes", "charges")

        search   = self.request.query_params.get("search")
        st       = self.request.query_params.get("status")
        cust     = self.request.query_params.get("customer")
        date_from = self.request.query_params.get("date_from")
        date_to   = self.request.query_params.get("date_to")

        if search:
            qs = qs.filter(
                Q(pi_number__icontains=search) | Q(customer__name__icontains=search)
            )
        if st:
            qs = qs.filter(status=st)
        if cust:
            qs = qs.filter(customer_id=cust)
        if date_from:
            qs = qs.filter(pi_date__gte=date_from)
        if date_to:
            qs = qs.filter(pi_date__lte=date_to)
        return qs

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return ProformaInvoiceWriteSerializer
        return ProformaInvoiceSerializer

    def perform_create(self, serializer):
        company = _company(self.request)
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        instance.save(update_fields=["financial_year"])

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["post"], url_path="from-sales-order")
    def from_sales_order(self, request):
        so_id = request.data.get("sales_order_id")
        if not so_id:
            return Response({"detail": "sales_order_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        company = _company(request)
        try:
            from django.db import transaction as db_transaction
            so = SalesOrder.objects.get(pk=so_id, company=company)
        except SalesOrder.DoesNotExist:
            return Response({"detail": "Sales order not found."}, status=status.HTTP_404_NOT_FOUND)

        from django.db import transaction as db_transaction
        from django.utils import timezone as tz
        with db_transaction.atomic():
            pi = ProformaInvoice.objects.create(
                company=company,
                sales_order=so,
                customer=so.customer,
                pi_date=tz.now().date(),
                created_by=request.user,
            )
            for so_item in so.items.all():
                ProformaInvoiceItem.objects.create(
                    proforma_invoice=pi,
                    item=so_item.item,
                    item_variant=so_item.item_variant,
                    quantity=so_item.quantity,
                    uom=so_item.uom,
                    rate=so_item.rate,
                    remarks=so_item.remarks,
                )
            for so_charge in so.charges.all():
                ProformaInvoiceCharge.objects.create(
                    proforma_invoice=pi,
                    name=so_charge.name,
                    charge_type=so_charge.charge_type,
                    calculation_type=so_charge.calculation_type,
                    rate=so_charge.rate,
                )
            pi.taxes.set(so.taxes.all())
            auto_assign_financial_year(pi, company)
            pi.save(update_fields=["financial_year"])
            pi.recompute_total()
            pi.refresh_from_db()

        return Response(ProformaInvoiceSerializer(pi).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="mark-sent")
    def mark_sent(self, request, pk=None):
        pi = self.get_object()
        try:
            pi.mark_sent()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        pi.refresh_from_db()
        return Response(ProformaInvoiceSerializer(pi).data)

    @action(detail=True, methods=["post"], url_path="customer-approved")
    def customer_approved(self, request, pk=None):
        pi = self.get_object()
        ser = CustomerApprovalNotesSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            pi.mark_customer_approved(notes=ser.validated_data.get("notes", ""))
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        pi.refresh_from_db()
        return Response(ProformaInvoiceSerializer(pi).data)

    @action(detail=True, methods=["post"], url_path="customer-rejected")
    def customer_rejected(self, request, pk=None):
        pi = self.get_object()
        ser = CustomerApprovalNotesSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            pi.mark_customer_rejected(notes=ser.validated_data.get("notes", ""))
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        pi.refresh_from_db()
        return Response(ProformaInvoiceSerializer(pi).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        pi = self.get_object()
        try:
            pi.cancel()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        pi.refresh_from_db()
        return Response(ProformaInvoiceSerializer(pi).data)

    @action(detail=True, methods=["get"], url_path="preview-purchase-order")
    def preview_purchase_order(self, request, pk=None):
        pi = self.get_object()
        company = _company(request)
        if pi.customer_approval_status != 'approved':
            return Response({"detail": "Purchase order can only be created after customer approval."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = preview_po_from_pi_bom(pi, company)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="create-purchase-order")
    def create_purchase_order(self, request, pk=None):
        pi = self.get_object()
        company = _company(request)
        if pi.customer_approval_status != 'approved':
            return Response({"detail": "Purchase order can only be created after customer approval."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = create_po_from_pi_bom(pi, company, request.user)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="send-email")
    def send_email(self, request, pk=None):
        pi = self.get_object()
        emails = [e for e in request.data.get("emails", []) if isinstance(e, str) and e.strip()]
        if not emails:
            return Response({"error": "Recipient email(s) required."}, status=status.HTTP_400_BAD_REQUEST)
        cc   = [e for e in request.data.get("cc",   []) if isinstance(e, str) and e.strip()]
        note = request.data.get("note", "")
        try:
            ProformaEmailService.send_pi_email(pi=pi, recipient_emails=emails, cc=cc, note=note, request=request)
        except Exception as e:
            return Response({"error": f"Failed to send email: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({"success": f"Proforma Invoice {pi.pi_number} sent to {', '.join(emails)}"})
