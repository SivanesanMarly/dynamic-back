from datetime import datetime, date, timedelta

from rest_framework.views import APIView, PermissionDenied
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from apps.purchases.models import PurchaseOrder
from apps.purchases.serializers_reports import (
    AgingReportSerializer, CombinedSupplierAgingSerializer, DueBillsReportSerializer,
    PO_GRN_Invoice_ReportSerializer, ProcurementReconciliationSerializer,
    SupplierOutstandingSerializer, PurchaseReturnReportSerializer, DebitNoteReportSerializer,
)
from apps.purchases.service.reports import (
    get_aging_report, get_combined_aging_report, get_due_bills_report,
    get_po_grn_invoice_report, get_procurement_reconciliation_report,
    get_supplier_outstanding_report, get_purchase_return_report, get_debit_note_report,
)
from apps.companies.views import CompanyScopedAPIView


class PO_GRN_Invoice_ReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, po_id):
        po = PurchaseOrder.objects.select_related("supplier").prefetch_related(
            "items__product",
            "items__uom",
        ).filter(id=po_id).first()

        if not po:
            return Response(
                {"detail": "Purchase Order not found"},
                status=404,
            )

        report_data = {
            "purchase_order_id": po.id,
            "order_number": po.order_number,
            "supplier_name": po.supplier.name,
            "order_date": po.order_date,
            "items": get_po_grn_invoice_report(po),
        }

        serializer = PO_GRN_Invoice_ReportSerializer(report_data)
        return Response(serializer.data)

# Supplier-wise Outstanding Report
class SupplierOutstandingReportView(CompanyScopedAPIView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        data = get_supplier_outstanding_report(company=company)
        serializer = SupplierOutstandingSerializer(data, many=True)
        return Response(serializer.data)

# Stock Received vs Invoiced Report
class StockReceivedInvoicedReportView(CompanyScopedAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = getattr(request, "company", None)

        if not company:
            raise PermissionDenied("Company not specified")

        filters = {
            "from_date": request.GET.get("from_date"),
            "to_date": request.GET.get("to_date"),
            "supplier": request.GET.get("supplier"),
            "purchase_order": request.GET.get("purchase_order"),
            "grn": request.GET.get("grn"),
            "status": request.GET.get("status"),
            "payment_status": request.GET.get("payment_status"),
            "payment_approval_status": request.GET.get("payment_approval_status"),
            "item": request.GET.get("item"),
            "unpaid_or_partial": request.GET.get("unpaid_or_partial"),
        }
        data = get_procurement_reconciliation_report(filters=filters, company=company)

        serializer = ProcurementReconciliationSerializer(data, many=True)
        return Response(serializer.data)

# Goal: Show invoices and unpaid balances aging by 30/60/90+ days.
class AgingReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        data = get_aging_report()
        serializer = AgingReportSerializer(data, many=True)
        return Response(serializer.data)


class CombinedAgingReportView(CompanyScopedAPIView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        data = get_combined_aging_report(company=company)
        serializer = CombinedSupplierAgingSerializer(data, many=True)
        return Response(serializer.data)

class DueBillsReportView(CompanyScopedAPIView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        from_date = request.GET.get("from_date")
        to_date = request.GET.get("to_date")
        supplier_id = request.GET.get("supplier")
        po_number = request.GET.get("po_number")
        period = request.GET.get("period")  # weekly / monthly

        from_date_dt = datetime.strptime(from_date, "%Y-%m-%d").date() if from_date else None
        to_date_dt = datetime.strptime(to_date, "%Y-%m-%d").date() if to_date else None

        report = get_due_bills_report(
            company=company,
            from_date=from_date_dt,
            to_date=to_date_dt,
            supplier_id=int(supplier_id) if supplier_id else None,
            po_number=po_number,
            period=period
        )

        serializer = DueBillsReportSerializer(report, many=True)
        return Response(serializer.data)


class PurchaseReturnReportView(CompanyScopedAPIView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        filters = {
            "from_date": request.GET.get("from_date"),
            "to_date": request.GET.get("to_date"),
            "supplier": request.GET.get("supplier"),
            "status": request.GET.get("status"),
            "grn": request.GET.get("grn"),
            "item": request.GET.get("item"),
            "search": request.GET.get("search"),
        }
        data = get_purchase_return_report(filters=filters, company=company)
        serializer = PurchaseReturnReportSerializer(data, many=True)
        return Response(serializer.data)


class DebitNoteReportView(CompanyScopedAPIView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = self.get_company()
        filters = {
            "from_date": request.GET.get("from_date"),
            "to_date": request.GET.get("to_date"),
            "supplier": request.GET.get("supplier"),
            "status": request.GET.get("status"),
            "purchase_return": request.GET.get("purchase_return"),
            "item": request.GET.get("item"),
            "search": request.GET.get("search"),
        }
        data = get_debit_note_report(filters=filters, company=company)
        serializer = DebitNoteReportSerializer(data, many=True)
        return Response(serializer.data)