from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import ProductionEntryViewSet

router = DefaultRouter()
router.register('entries', ProductionEntryViewSet, basename='production-entry')

urlpatterns = [
    path('', include(router.urls)),
]
