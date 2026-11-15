from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.bom.views import (
    BOMViewSet,
    ItemAttributeValueViewSet,
    ItemAttributeViewSet,
    ItemVariantViewSet,
)

router = DefaultRouter()
router.register(r"attributes", ItemAttributeViewSet, basename="item-attribute")
router.register(r"attribute-values", ItemAttributeValueViewSet, basename="item-attribute-value")
router.register(r"variants", ItemVariantViewSet, basename="item-variant")
router.register(r"boms", BOMViewSet, basename="bom")

urlpatterns = [
    path("", include(router.urls)),
]
