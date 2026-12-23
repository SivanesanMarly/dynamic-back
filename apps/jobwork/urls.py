from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ItemRollSpecViewSet,
    JobWorkCategoryViewSet,
    JobWorkerRateViewSet,
    JobWorkerViewSet,
    JobWorkOrderViewSet,
    JobWorkSetupView,
    JobWorkStatusView,
    JobWorkStageViewSet,
    JobWorkTypeViewSet,
    JobWorkOperationsView,
)

router = DefaultRouter()
# Phase 1 – masters
router.register(r"categories", JobWorkCategoryViewSet, basename="jobwork-category")
router.register(r"types", JobWorkTypeViewSet, basename="jobwork-type")
router.register(r"workers", JobWorkerViewSet, basename="jobwork-worker")
router.register(r"rates", JobWorkerRateViewSet, basename="jobwork-rate")
router.register(r"roll-specs", ItemRollSpecViewSet, basename="jobwork-roll-spec")
# Phase 2 – job work orders
router.register(r"orders", JobWorkOrderViewSet, basename="jobwork-order")
router.register(r"stages", JobWorkStageViewSet, basename="jobwork-stage")

urlpatterns = [
    path("status/", JobWorkStatusView.as_view(), name="jobwork-status"),
    path("setup/", JobWorkSetupView.as_view(), name="jobwork-setup"),
    path("operations/<str:resource>/", JobWorkOperationsView.as_view(), name="jobwork-operations"),
    path("", include(router.urls)),
]
