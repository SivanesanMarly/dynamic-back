from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    CustomerItemRateViewSet,
    SalesInvoiceViewSet,
    SalesOrderViewSet,
    SalesOrderDashboardSummaryView,
    ProformaInvoiceViewSet,
)

router = DefaultRouter()
router.register(r"customer-item-rates", CustomerItemRateViewSet, basename="customer-item-rates")
router.register(r"sales-invoices",      SalesInvoiceViewSet,     basename="sales-invoices")
router.register(r"sales-orders",        SalesOrderViewSet,       basename="sales-orders")
router.register(r"proforma-invoices",   ProformaInvoiceViewSet,  basename="proforma-invoices")

urlpatterns = [
    path("sales-orders/dashboard-summary/", SalesOrderDashboardSummaryView.as_view(), name="sales-order-dashboard-summary"),
    path("", include(router.urls)),
]
