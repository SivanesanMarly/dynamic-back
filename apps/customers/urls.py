from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import CustomerViewSet, CustomerLedgerEntryViewSet

router = DefaultRouter()
router.register(r"customers", CustomerViewSet, basename="customer")

ledger_router = DefaultRouter()
ledger_router.register(r"ledger-entries", CustomerLedgerEntryViewSet, basename="customer-ledger-entry")

urlpatterns = [
    path("", include(router.urls)),
    path("customers/", include(ledger_router.urls)),
]
