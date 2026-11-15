from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import CustomerRateMasterViewSet

router = DefaultRouter()
router.register(r"rates", CustomerRateMasterViewSet, basename="customer-rate")

urlpatterns = [
    path("", include(router.urls)),
]
