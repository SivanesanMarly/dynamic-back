# urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import SupplierLedgerEntryViewSet, SupplierViewSet

router = DefaultRouter()
router.register(r"suppliers", SupplierViewSet, basename="supplier")
router.register(r'suppliers/ledger-entries', SupplierLedgerEntryViewSet, basename='supplier-ledger-entry')

urlpatterns = [
    path("", include(router.urls)),
]
