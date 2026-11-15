from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.http import HttpResponse

from apps.purchases.models import PurchaseInvoice
from apps.purchases.service.tally_export_service import export_multiple_purchases_to_excel, export_purchase_tally_format

class PurchaseBulkTallyExportView(APIView):
    """
    Export multiple purchase invoices to Tally Excel
    """

    def get(self, request):
        try:
            invoice_ids = request.GET.get("invoice_ids")
            date_from = request.GET.get("from")
            date_to = request.GET.get("to")

            invoices = PurchaseInvoice.objects.filter(status__in=["verified", "approved"])

            # 🔹 Filter by invoice IDs
            if invoice_ids:
                ids = [int(i) for i in invoice_ids.split(",")]
                invoices = invoices.filter(id__in=ids)

            # 🔹 Filter by date range
            if date_from and date_to:
                invoices = invoices.filter(
                    invoice_date__range=[date_from, date_to]
                )

            if not invoices.exists():
                return Response(
                    {"error": "No invoices found"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # excel_file = export_multiple_purchases_to_excel(invoices)
            excel_file = export_purchase_tally_format(invoices)

            response = HttpResponse(
                excel_file,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

            response["Content-Disposition"] = (
                'attachment; filename="purchase_bulk_export.xlsx"'
            )

            return response

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )