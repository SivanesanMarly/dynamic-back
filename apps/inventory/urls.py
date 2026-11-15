# inventory/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from apps.inventory.views import (
    WarehouseViewSet,
    DepartmentViewSet,
    EmployeeDepartmentAccessViewSet,
    StockTransferViewSet,
    StockOpeningViewSet,
    GRNEntryViewSet,
    StockLedgerViewSet,
    # Reports
    WarehouseStockSummaryView,
    DepartmentStockReportView,
    ItemWiseStockReportView,
    AgingReportView,
    StockLedgerReportView,
    GRNRegisterView,
    TransferHistoryView,
    DeadStockReportView,
    AdvancedStockReportView,
    AdvancedStockExportView,
    InventoryDashboardSummaryView,
    PackingStockReportView,
    LowStockReportView,
)

router = DefaultRouter()
router.register(r"warehouses",           WarehouseViewSet,              basename="warehouses")
router.register(r"departments",          DepartmentViewSet,             basename="departments")
router.register(r"access",               EmployeeDepartmentAccessViewSet, basename="dept-access")
router.register(r"transfers",            StockTransferViewSet,          basename="transfers")
router.register(r"opening-stock",        StockOpeningViewSet,           basename="opening-stock")
router.register(r"grn-entries",          GRNEntryViewSet,               basename="grn-entries")
router.register(r"ledger",               StockLedgerViewSet,            basename="stock-ledger")

urlpatterns = [
    path("", include(router.urls)),

    # Reports
    path("reports/warehouse-stock/",   WarehouseStockSummaryView.as_view(),  name="report-warehouse-stock"),
    path("reports/department-stock/",  DepartmentStockReportView.as_view(),  name="report-dept-stock"),
    path("reports/item-stock/",        ItemWiseStockReportView.as_view(),    name="report-item-stock"),
    path("reports/aging/",             AgingReportView.as_view(),            name="report-aging"),
    path("reports/stock-ledger/",      StockLedgerReportView.as_view(),      name="report-stock-ledger"),
    path("reports/grn-register/",      GRNRegisterView.as_view(),            name="report-grn-register"),
    path("reports/transfer-history/",  TransferHistoryView.as_view(),        name="report-transfer-history"),
    path("reports/dead-stock/",        DeadStockReportView.as_view(),        name="report-dead-stock"),
    path("reports/advanced-stock/",    AdvancedStockReportView.as_view(),    name="report-advanced-stock"),
    path("reports/advanced-stock/export/", AdvancedStockExportView.as_view(), name="report-advanced-stock-export"),
    path("reports/dashboard-summary/",    InventoryDashboardSummaryView.as_view(), name="report-inventory-dashboard-summary"),
    path("reports/packing-stock/",        PackingStockReportView.as_view(),        name="report-packing-stock"),
    path("reports/low-stock/",            LowStockReportView.as_view(),            name="report-low-stock"),
]
