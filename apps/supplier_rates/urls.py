from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import SupplierRateMasterViewSet

router = DefaultRouter()
router.register(r"rates", SupplierRateMasterViewSet, basename="supplier-rate")

urlpatterns = [
    path("", include(router.urls)),
]
