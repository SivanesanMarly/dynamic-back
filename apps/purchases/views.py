from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from django.db.models import Sum, Subquery, OuterRef, F, Value, Count
from django.db.models.functions import Coalesce
from decimal import Decimal

from datetime import timedelta

from apps.purchases.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderDeliverySchedule,
    GoodsReceiptNote,
    GoodsReceiptNoteItem,
    PurchaseInvoice,
    PurchasePayment,
    PurchaseReturn,
    DebitNote,
)
from apps.purchases.serializers import (
    PurchaseOrderSerializer,
    GoodsReceiptNoteSerializer,
    PurchaseInvoiceSerializer,
    PurchasePaymentSerializer,
    GRNToInvoiceSerializer,
    SupplierLedgerSerializer,
    PurchaseReturnSerializer,
    DebitNoteSerializer,
)
from apps.purchases.permissions import CanApproveGRN
from apps.purchases.services import change_po_status
from apps.suppliers.models import SupplierLedgerEntry
from apps.purchases.service.purchase_order_service import PurchaseOrderService
from apps.purchases.filters.purchase_order_filters import PurchaseOrderFilter
from apps.purchases.filters.grn_filters import GoodsReceiptNoteFilter
from apps.purchases.filters.purchase_invoice_filters import PurchaseInvoiceFilter
from apps.companies.views import CompanyScopedViewSet
from apps.core.pagination import BasePagination
from apps.accounting.services import auto_assign_financial_year
from rest_framework.exceptions import PermissionDenied

# class PurchaseOrderViewSet(viewsets.ModelViewSet):
class PurchaseOrderViewSet(CompanyScopedViewSet):
    queryset = PurchaseOrder.objects.select_related("supplier").prefetch_related(
        "items",
        "items__delivery_schedules"
    )
    serializer_class = PurchaseOrderSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BasePagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = PurchaseOrderFilter

    search_fields = ["order_number", "supplier__name"]

    def get_queryset(self):
        ordered_subq = Subquery(
            PurchaseOrderItem.objects.filter(purchase_order=OuterRef("pk"))
            .values("purchase_order")
            .annotate(s=Sum("quantity"))
            .values("s")[:1]
        )
        amount_subq = Subquery(
            PurchaseOrderItem.objects.filter(purchase_order=OuterRef("pk"))
            .values("purchase_order")
            .annotate(s=Sum(F("quantity") * F("rate")))
            .values("s")[:1]
        )
        received_subq = Subquery(
            GoodsReceiptNoteItem.objects.filter(grn__purchase_order=OuterRef("pk"))
            .values("grn__purchase_order")
            .annotate(s=Sum("quantity_received"))
            .values("s")[:1]
        )
        return super().get_queryset().annotate(
            _total_ordered=Coalesce(ordered_subq, Value(Decimal("0.00"))),
            _total_amount=Coalesce(amount_subq, Value(Decimal("0.00"))),
            _total_received=Coalesce(received_subq, Value(Decimal("0.00"))),
        )

    def perform_create(self, serializer):
        from apps.purchases.utils.po_number import generate_po_number
        from apps.accounting.services import get_financial_year_for_date
        from django.utils import timezone

        company = self.get_company()
        financial_year = get_financial_year_for_date(company, timezone.now().date())
        order_number = generate_po_number(company, financial_year)

        instance = serializer.save(created_by=self.request.user, order_number=order_number)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        po = self.get_object()
        approval_remarks = request.data.get("approval_remarks", "")
        # Save approval remarks separately
        if approval_remarks:
            po.approval_remarks = approval_remarks
            po.save()

        change_po_status(po=po, new_status="approved", user=request.user)
        return Response({"status": po.status})

    @action(detail=True, methods=["post"])
    def order(self, request, pk=None):
        po = self.get_object()
        change_po_status(po=po, new_status="ordered", user=request.user)
        return Response({"status": po.status})

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        po = self.get_object()

        try:
            change_po_status(po=po, new_status="received", user=request.user)
        except ValidationError as e:
            return Response(
                {"detail": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )

        return Response({"status": po.status})

    @action(detail=True, methods=["post"])
    def email_po(self, request, pk=None):
        po = self.get_object()
        print("po", po)
        emails = request.data.get("emails")  # expect a list of emails
        template = request.data.get("template")

        if not emails:
            # fallback to single email key for backward compatibility
            single_email = request.data.get("email")
            if not single_email:
                return Response(
                    {"error": "Recipient email(s) are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            emails = [single_email]

        # Validate that all items are non-empty strings
        emails = [e for e in emails if isinstance(e, str) and e.strip()]
        if not emails:
            return Response(
                {"error": "No valid recipient email provided"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Use service layer to send email
        try:
            PurchaseOrderService.send_po_email(po=po, recipient_emails=emails, template=template, request=request)
        except Exception as e:
            return Response(
                {"error": f"Failed to send email: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        return Response({"success": f"PO sent to {', '.join(emails)}"})

    @action(detail=False, methods=["get"], url_path="pending-grn-summary")
    def pending_grn_summary(self, request):
        qs = self.get_queryset().filter(status__in=["ordered", "partially_received"])
        agg = qs.aggregate(
            po_count=Count("id"),
            total_ordered=Sum("_total_ordered"),
            total_received=Sum("_total_received"),
        )
        total_ordered = agg["total_ordered"] or Decimal("0.00")
        total_received = agg["total_received"] or Decimal("0.00")
        return Response({
            "count": agg["po_count"] or 0,
            "total_pending_qty": float(total_ordered - total_received),
        })

    @action(detail=False, methods=["get"], url_path="upcoming-delivery-schedules")
    def upcoming_delivery_schedules(self, request):
        days_ahead = int(request.query_params.get("days", 30))
        today = timezone.now().date()
        end_date = today + timedelta(days=days_ahead)

        # Use the company-scoped PO queryset to get valid PO IDs
        po_ids = self.get_queryset().filter(
            status__in=["approved", "ordered", "partially_received"]
        ).values_list("id", flat=True)

        schedules = (
            PurchaseOrderDeliverySchedule.objects.filter(
                purchase_order_item__purchase_order_id__in=po_ids,
                expected_date__gte=today,
                expected_date__lte=end_date,
            )
            .select_related(
                "purchase_order_item__product",
                "purchase_order_item__uom",
                "purchase_order_item__purchase_order",
                "purchase_order_item__purchase_order__supplier",
            )
            .order_by("expected_date")[:50]
        )

        data = []
        for sch in schedules:
            item = sch.purchase_order_item
            po = item.purchase_order
            data.append({
                "id": sch.id,
                "expected_date": str(sch.expected_date),
                "quantity": str(sch.quantity),
                "uom_name": item.uom.name,
                "remarks": sch.remarks,
                "po_id": po.id,
                "po_number": po.order_number,
                "po_status": po.status,
                "supplier_name": po.supplier.name,
                "product_name": item.product.name,
            })

        return Response(data)

    @action(detail=False, methods=["get"], url_path="pending-delivery-schedules")
    def pending_delivery_schedules(self, request):
        today = timezone.now().date()

        po_ids = self.get_queryset().filter(
            status__in=["approved", "ordered", "partially_received"]
        ).values_list("id", flat=True)

        schedules = (
            PurchaseOrderDeliverySchedule.objects.filter(
                purchase_order_item__purchase_order_id__in=po_ids,
                expected_date__lt=today,
            )
            .select_related(
                "purchase_order_item__product",
                "purchase_order_item__uom",
                "purchase_order_item__purchase_order",
                "purchase_order_item__purchase_order__supplier",
            )
            .order_by("expected_date")[:50]
        )

        data = []
        for sch in schedules:
            item = sch.purchase_order_item
            po = item.purchase_order
            data.append({
                "id": sch.id,
                "expected_date": str(sch.expected_date),
                "quantity": str(sch.quantity),
                "uom_name": item.uom.name,
                "remarks": sch.remarks,
                "po_id": po.id,
                "po_number": po.order_number,
                "po_status": po.status,
                "supplier_name": po.supplier.name,
                "product_name": item.product.name,
            })

        return Response(data)

class GoodsReceiptNoteViewSet(CompanyScopedViewSet):
    queryset = GoodsReceiptNote.objects.select_related(
        "supplier", "purchase_order", "warehouse"
    ).prefetch_related("items")

    serializer_class = GoodsReceiptNoteSerializer
    # permission_classes = [IsAuthenticated, CanApproveGRN]
    permission_classes = [IsAuthenticated]
    pagination_class = BasePagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = GoodsReceiptNoteFilter

    def perform_create(self, serializer):
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.delete()
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    def get_queryset(self):
        queryset = super().get_queryset()
        queryset = queryset.select_related(
            "supplier", "purchase_order", "warehouse", "approved_by"
        ).prefetch_related(
            "items",
            "items__product"
        )

        supplier = self.request.query_params.get("supplier")
        status_param = self.request.query_params.get("status")

        if supplier:
            queryset = queryset.filter(supplier_id=supplier)

        if status_param:
            queryset = queryset.filter(status=status_param)

        items_count_subq = Subquery(
            GoodsReceiptNoteItem.objects.filter(grn=OuterRef("pk"))
            .values("grn")
            .annotate(c=Count("id"))
            .values("c")[:1]
        )
        received_subq = Subquery(
            GoodsReceiptNoteItem.objects.filter(grn=OuterRef("pk"))
            .values("grn")
            .annotate(s=Sum("quantity_received"))
            .values("s")[:1]
        )
        ordered_subq = Subquery(
            PurchaseOrderItem.objects.filter(purchase_order=OuterRef("purchase_order"))
            .values("purchase_order")
            .annotate(s=Sum("quantity"))
            .values("s")[:1]
        )
        return queryset.annotate(
            _total_items=Coalesce(items_count_subq, Value(0)),
            _total_received=Coalesce(received_subq, Value(Decimal("0.00"))),
            _total_ordered=Coalesce(ordered_subq, Value(Decimal("0.00"))),
        ).order_by("-id")

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        grn = self.get_object()
        # grn.confirm_receipt(user=request.user)
        try:
            grn.confirm_receipt(user=request.user)
        except ValidationError as e:
            # e.message_dict is for dict-based ValidationErrors
            # e.messages is for simple list-based ValidationErrors
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None)
            return Response(
                errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {"status": "received", "grn_number": grn.grn_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        grn = self.get_object()
        try:
            grn.approve_grn(user=request.user)
        except ValidationError as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None)
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"status": "approved", "grn_number": grn.grn_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        grn = self.get_object()
        grn.cancel_receipt(user=request.user)
        return Response(
            {"status": "cancelled", "grn_number": grn.grn_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="create-invoice")
    def create_invoice(self, request, pk=None):
        serializer = GRNToInvoiceSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            invoice = serializer.save()

        return Response(
            PurchaseInvoiceSerializer(invoice).data,
            status=status.HTTP_201_CREATED,
        )


class PurchaseInvoiceViewSet(CompanyScopedViewSet):
    queryset = PurchaseInvoice.objects.all()
    serializer_class = PurchaseInvoiceSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BasePagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = PurchaseInvoiceFilter

    def get_queryset(self):
        queryset = super().get_queryset()
        queryset = queryset.select_related(
            "supplier", "grn", "purchase_order"
        ).prefetch_related(
            "items",
            "items__product",
            "items__uom",
            "items__taxes",
            "charges",
            "charges__taxes",
        ).order_by("-id")
        # payment_status = self.request.query_params.get("payment_status")
        # if payment_status:
        #     queryset = queryset.filter(payment_approval_status=payment_status)
        return queryset

    def perform_create(self, serializer):
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    # POST /purchase-invoices/{id}/verify-invoice/
    @action(detail=True, methods=["post"], url_path="verify-invoice")
    def verify_invoice(self, request, pk=None):
        invoice = self.get_object()
        remarks = request.data.get("remarks", "")
        try:
            invoice.verify_invoice(user=request.user, verified_remarks=remarks)
        except ValidationError as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None)
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(invoice)
        return Response(serializer.data, status=status.HTTP_200_OK)

    # ----------------------------
    # Payment approval action
    # ----------------------------
    @action(detail=True, methods=["post"], url_path="approve-payment")
    def approve_payment(self, request, pk=None):
        invoice = self.get_object()
        remarks = request.data.get("remarks", "")

        if invoice.status != "verified":
            return Response(
                {"detail": "Invoice must be verified before approval."},
                status=status.HTTP_400_BAD_REQUEST
            )

        invoice.payment_approval_status = "approved"
        invoice.payment_approved_by = request.user
        invoice.payment_approved_at = timezone.now()
        invoice.payment_approval_remarks = remarks
        invoice.save(update_fields=["payment_approval_status", "payment_approved_by", "payment_approved_at", "payment_approval_remarks"])

        return Response(
            {
                "status": "approved",
                "invoice_number": invoice.invoice_number,
                "remarks": remarks
            },
            status=status.HTTP_200_OK,
        )

    # POST /purchase-invoices/{id}/cancel-invoice/
    @action(detail=True, methods=["post"], url_path="cancel-invoice")
    def cancel_invoice(self, request, pk=None):
        invoice = self.get_object()

        try:
            invoice.cancel_invoice(user=request.user)
        except ValidationError as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None)
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "status": "cancelled",
                "invoice_number": invoice.invoice_number,
            },
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Payment rejection action
    # ----------------------------
    @action(detail=True, methods=["post"], url_path="reject-payment")
    def reject_payment(self, request, pk=None):
        invoice = self.get_object()
        remarks = request.data.get("remarks", "")

        if invoice.payment_approval_status == "rejected":
            return Response(
                {"detail": "Payment already rejected."},
                status=status.HTTP_400_BAD_REQUEST
            )

        invoice.payment_approval_status = "rejected"
        invoice.payment_approved_by = request.user
        invoice.payment_approved_at = timezone.now()
        invoice.payment_approval_remarks = remarks
        # Clear any previous re-approval data when re-rejecting
        invoice.reapproval_remarks = None
        invoice.reapproved_by = None
        invoice.reapproved_at = None
        invoice.save(update_fields=[
            "payment_approval_status", "payment_approved_by", "payment_approved_at",
            "payment_approval_remarks", "reapproval_remarks", "reapproved_by", "reapproved_at"
        ])

        return Response(
            {"status": "rejected", "invoice_number": invoice.invoice_number, "remarks": remarks},
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Re-approve rejected payment
    # ----------------------------
    @action(detail=True, methods=["post"], url_path="reapprove-payment")
    def reapprove_payment(self, request, pk=None):
        invoice = self.get_object()
        remarks = request.data.get("remarks", "")

        if invoice.payment_approval_status != "rejected":
            return Response(
                {"detail": "Only rejected payments can be re-approved."},
                status=status.HTTP_400_BAD_REQUEST
            )

        invoice.payment_approval_status = "approved"
        invoice.reapproval_remarks = remarks
        invoice.reapproved_by = request.user
        invoice.reapproved_at = timezone.now()
        invoice.save(update_fields=[
            "payment_approval_status", "reapproval_remarks", "reapproved_by", "reapproved_at"
        ])

        return Response(
            {"status": "approved", "invoice_number": invoice.invoice_number},
            status=status.HTTP_200_OK,
        )


class PurchasePaymentViewSet(CompanyScopedViewSet):
    queryset = PurchasePayment.objects.select_related(
        "supplier",
        "invoice__company",
    ).prefetch_related(
        "supplier__addresses",
        "supplier__contacts",
    )
    serializer_class = PurchasePaymentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if params.get('invoice'):
            qs = qs.filter(invoice_id=params['invoice'])
        if params.get('supplier'):
            qs = qs.filter(supplier_id=params['supplier'])
        if params.get('date_from'):
            qs = qs.filter(payment_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(payment_date__lte=params['date_to'])
        if params.get('bill_no'):
            qs = qs.filter(invoice__invoice_number__icontains=params['bill_no'])
        return qs.order_by('-payment_date', '-id')

    def perform_create(self, serializer):
        invoice = serializer.validated_data.get("invoice")
        if invoice and invoice.payment_approval_status != "approved":
            raise ValidationError(
                "Payment not allowed. Invoice not approved."
            )
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.delete()
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=["post"], url_path="send-details")
    def send_details(self, request, pk=None):
        """POST /api/purchases/purchase-payments/{id}/send-details/"""
        payment = self.get_object()
        emails = request.data.get("emails", [])
        emails = [e for e in emails if isinstance(e, str) and e.strip()]
        if not emails:
            return Response({"error": "Recipient email(s) are required"}, status=400)
        try:
            from apps.purchases.service.payment_details_service import PaymentDetailsService
            PaymentDetailsService.send_email(payment=payment, recipient_emails=emails, request=request)
        except Exception as e:
            return Response({"error": f"Failed to send email: {str(e)}"}, status=500)
        return Response({"success": f"Payment details sent to {', '.join(emails)}"})


class SupplierLedgerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SupplierLedgerSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        supplier_id = self.kwargs["supplier_id"]
        return SupplierLedgerEntry.objects.filter(
            supplier_id=supplier_id
        ).order_by("-created_at")

    @action(detail=False, methods=["get"])
    def balance(self, request, supplier_id=None):
        qs = self.get_queryset()
        totals = qs.aggregate(
            debit=Sum("debit_amount"),
            credit=Sum("credit_amount")
        )
        debit = totals["debit"] or Decimal("0.00")
        credit = totals["credit"] or Decimal("0.00")

        return Response({
            "debit": debit,
            "credit": credit,
            "balance": debit - credit
        })


class PurchaseReturnViewSet(CompanyScopedViewSet):
    queryset = PurchaseReturn.objects.select_related(
        "supplier", "grn", "invoice", "warehouse", "confirmed_by"
    ).prefetch_related("items", "items__product", "items__uom")
    serializer_class = PurchaseReturnSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BasePagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    search_fields = ["return_number", "supplier__name"]
    ordering_fields = ["return_date", "id", "total_amount"]

    def get_queryset(self):
        qs = super().get_queryset()
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        supplier = self.request.query_params.get("supplier")
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        return qs.order_by("-id")

    def perform_create(self, serializer):
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        purchase_return = self.get_object()
        try:
            purchase_return.confirm_return(user=request.user)
        except ValidationError as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None) or e.messages
            return Response({"detail": errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"detail": [str(e)]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"status": "confirmed", "return_number": purchase_return.return_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        purchase_return = self.get_object()
        try:
            purchase_return.cancel_return(user=request.user)
        except Exception as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None) or str(e)
            return Response({"detail": errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"status": "cancelled", "return_number": purchase_return.return_number},
            status=status.HTTP_200_OK,
        )


class DebitNoteViewSet(CompanyScopedViewSet):
    queryset = DebitNote.objects.select_related(
        "supplier", "purchase_return", "invoice", "approved_by"
    ).prefetch_related(
        "items", "items__product", "items__uom", "items__taxes",
        "charges", "charges__taxes",
    )
    serializer_class = DebitNoteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BasePagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    search_fields = ["debit_note_number", "supplier__name"]
    ordering_fields = ["date", "id", "grand_total"]

    def get_queryset(self):
        qs = super().get_queryset()
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        supplier = self.request.query_params.get("supplier")
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        return qs.order_by("-id")

    def perform_create(self, serializer):
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        debit_note = self.get_object()
        try:
            debit_note.approve(user=request.user)
        except Exception as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None) or str(e)
            return Response({"detail": errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"status": "approved", "debit_note_number": debit_note.debit_note_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        debit_note = self.get_object()
        try:
            debit_note.cancel(user=request.user)
        except Exception as e:
            errors = getattr(e, "message_dict", None) or getattr(e, "messages", None) or str(e)
            return Response({"detail": errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"status": "cancelled", "debit_note_number": debit_note.debit_note_number},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="available-for-payment")
    def available_for_payment(self, request):
        """Returns approved DNs with remaining balance for a supplier (for use as payment)."""
        from apps.purchases.serializers import DebitNoteMinimalSerializer
        supplier_id = request.query_params.get("supplier")
        if not supplier_id:
            return Response({"detail": "supplier query param is required."}, status=status.HTTP_400_BAD_REQUEST)
        qs = self.get_queryset().filter(status="approved", supplier_id=supplier_id)
        results = [dn for dn in qs if dn.available_amount > 0]
        return Response(DebitNoteMinimalSerializer(results, many=True).data)

# ─────────────────────────────────────────────────────────────
# Auto Purchase Order Dashboard Summary
# ─────────────────────────────────────────────────────────────
class AutoPODashboardSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = request.company
        base_qs = PurchaseOrder.objects.filter(company=company, source='sales_order')

        def _summary(qs):
            agg = qs.aggregate(
                po_count=Count('id', distinct=True),
                item_count=Count('items__id'),
                total_value=Coalesce(Sum(F('items__quantity') * F('items__rate')), Decimal('0')),
            )
            return {
                'po_count':    agg['po_count'] or 0,
                'item_count':  agg['item_count'] or 0,
                'total_value': str((agg['total_value'] or Decimal('0')).quantize(Decimal('0.01'))),
            }

        return Response({
            'pending':  _summary(base_qs.filter(status='draft')),
            'approved': _summary(base_qs.filter(status='approved')),
        })


# ─────────────────────────────────────────────────────────────
# Purchase Invoice Dashboard Summary
# ─────────────────────────────────────────────────────────────
class PurchaseInvoiceDashboardSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = request.company
        qs = PurchaseInvoice.objects.filter(company=company)

        statuses = ["draft", "verified", "approved", "rejected", "cancelled"]
        status_counts = {s: 0 for s in statuses}
        for row in qs.values("status").annotate(count=Count("id")):
            if row["status"] in status_counts:
                status_counts[row["status"]] = row["count"]

        payment_statuses = ["unpaid", "partially_paid", "paid"]
        payment_status_counts = {s: 0 for s in payment_statuses}
        for row in qs.exclude(status="cancelled").values("payment_status").annotate(count=Count("id")):
            if row["payment_status"] in payment_status_counts:
                payment_status_counts[row["payment_status"]] = row["count"]

        return Response({
            "status_counts": status_counts,
            "total": sum(status_counts.values()),
            "payment_status_counts": payment_status_counts,
        })

