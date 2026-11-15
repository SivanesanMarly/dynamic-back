from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    PackingBoxViewSet,
    CustomerDeliveryChallanViewSet,
    JobWorkChallanViewSet,
    JobWorkReceiptViewSet,
    StockAvailabilityView,
    StockAvailabilityAllView,
    BoxItemsView,
    DeliveryDashboardSummaryView,
    SalesPipelineSummaryView,
    InventoryBrowseView,
    CreditCheckView,
)

router = DefaultRouter()
router.register(r"packing-boxes",     PackingBoxViewSet,              basename="packing-boxes")
router.register(r"customer-dc",       CustomerDeliveryChallanViewSet, basename="customer-dc")
router.register(r"job-work-dc",       JobWorkChallanViewSet,          basename="job-work-dc")
router.register(r"job-work-receipts", JobWorkReceiptViewSet,          basename="job-work-receipts")

urlpatterns = [
    path("", include(router.urls)),
    path("stock-availability/",           StockAvailabilityView.as_view(),     name="stock-availability"),
    path("stock-availability-all/",       StockAvailabilityAllView.as_view(),  name="stock-availability-all"),
    path("packing-boxes/<int:pk>/items/", BoxItemsView.as_view(),              name="box-items"),
    path("dashboard-summary/",            DeliveryDashboardSummaryView.as_view(), name="delivery-dashboard-summary"),
    path("pipeline-summary/",             SalesPipelineSummaryView.as_view(),  name="sales-pipeline-summary"),
    path("inventory-browse/",             InventoryBrowseView.as_view(),       name="delivery-inventory-browse"),
    path("credit-check/",                 CreditCheckView.as_view(),           name="delivery-credit-check"),
]
