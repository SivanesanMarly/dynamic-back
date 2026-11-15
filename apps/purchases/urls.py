from rest_framework.routers import DefaultRouter
from django.urls import path, include

from apps.purchases.views import (
    PurchaseOrderViewSet,
    GoodsReceiptNoteViewSet,
    PurchaseInvoiceViewSet,
    PurchasePaymentViewSet,
    SupplierLedgerViewSet,
    PurchaseReturnViewSet,
    DebitNoteViewSet,
    PurchaseInvoiceDashboardSummaryView,
    AutoPODashboardSummaryView,
)
from apps.purchases.views_reports import (
    AgingReportView, CombinedAgingReportView, DueBillsReportView,
    PO_GRN_Invoice_ReportView, StockReceivedInvoicedReportView,
    SupplierOutstandingReportView, PurchaseReturnReportView, DebitNoteReportView,
)
from apps.purchases.tally_export_view import PurchaseBulkTallyExportView

from apps.purchases.views_dashboard import PurchaseTrendView



router = DefaultRouter()
router.register(r"purchase-orders", PurchaseOrderViewSet, basename="purchase-orders")
router.register(r"goods-receipts", GoodsReceiptNoteViewSet, basename="goods-receipts")
router.register(r"purchase-invoices", PurchaseInvoiceViewSet, basename="purchase-invoices")
router.register(r"purchase-payments", PurchasePaymentViewSet, basename="purchase-payments")
router.register(r"purchase-returns", PurchaseReturnViewSet, basename="purchase-returns")
router.register(r"debit-notes", DebitNoteViewSet, basename="debit-notes")

supplier_ledger = SupplierLedgerViewSet.as_view({
    "get": "list"
})

supplier_balance = SupplierLedgerViewSet.as_view({
    "get": "balance"
})

urlpatterns = [
    path("", include(router.urls)),
    path(
        "suppliers/<int:supplier_id>/ledger/",
        supplier_ledger,
        name="supplier-ledger",
    ),
    path(
        "suppliers/<int:supplier_id>/ledger/balance/",
        supplier_balance,
        name="supplier-balance",
    ),
    path(
        "reports/po-grn-invoice/<int:po_id>/",
        PO_GRN_Invoice_ReportView.as_view(),
        name="po-grn-invoice-report",
    ),
    path("reports/supplier-outstanding/", SupplierOutstandingReportView.as_view(), name="supplier-outstanding-report"),
    path("reports/stock-received-invoiced/", StockReceivedInvoicedReportView.as_view(), name="stock-received-invoiced-report"),
    path("reports/aging/", AgingReportView.as_view(), name="aging-report"),
    path("reports/aging/combined/", CombinedAgingReportView.as_view(), name="combined-aging-report"),
    path("reports/due-bills/", DueBillsReportView.as_view(), name="due-bills-report"),
    path("reports/purchase-returns/", PurchaseReturnReportView.as_view(), name="purchase-return-report"),
    path("reports/debit-notes/", DebitNoteReportView.as_view(), name="debit-note-report"),

    path(
        "tally-export/bulk/",
        PurchaseBulkTallyExportView.as_view(),
        name="purchase-bulk-tally-export"
    ),
    path(
        "dashboard-summary/",
        PurchaseInvoiceDashboardSummaryView.as_view(),
        name="purchase-invoice-dashboard-summary"
    ),
    path(
        "auto-po-summary/",
        AutoPODashboardSummaryView.as_view(),
        name="auto-po-dashboard-summary"
    ),

     path(
        "dashboard/trends/",
        PurchaseTrendView.as_view(),
        name="purchase-dashboard-trends",
    ),
    # Combine Excel export directly in the API (?export=csv or ?export=xlsx)
]


# POST   /purchase-orders/
# POST   /purchase-orders/{id}/approve/
# POST   /purchase-orders/{id}/order/

# POST   /goods-receipts/
# POST   /goods-receipts/{id}/confirm/
# POST   /goods-receipts/{id}/cancel/
# POST   /goods-receipts/{id}/create-invoice/

# GET    /purchase-invoices/

# POST /purchase-invoices/{id}/verify-invoice/
# POST /purchase-invoices/42/approve-payment/
# Content-Type: application/json

# {
#     "remarks": "Approved by finance manager"
# }

# POST   /purchase-payments/

# GET    /suppliers/{id}/ledger/
# GET    /suppliers/{id}/ledger/balance/