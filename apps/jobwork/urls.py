from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ItemRollSpecViewSet,
    JobWorkCategoryViewSet,
    JobWorkCompanyMembersView,
    JobWorkDashboardView,
    JobWorkLedgerView,
    JobWorkerRateViewSet,
    JobWorkerViewSet,
    JobWorkOperationActionView,
    JobWorkOperationDetailView,
    JobWorkOperationsView,
    JobWorkOrderViewSet,
    JobWorkSetupView,
    JobWorkStageViewSet,
    JobWorkStatusView,
    JobWorkTypeViewSet,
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
    path("members/", JobWorkCompanyMembersView.as_view(), name="jobwork-members"),
    path("dashboard/", JobWorkDashboardView.as_view(), name="jobwork-dashboard"),
    path("ledger/", JobWorkLedgerView.as_view(), name="jobwork-ledger"),
    path("operations/<str:resource>/", JobWorkOperationsView.as_view(), name="jobwork-operations"),
    path(
        "operations/<str:resource>/<int:pk>/",
        JobWorkOperationDetailView.as_view(),
        name="jobwork-operation-detail",
    ),
    path(
        "operations/<str:resource>/<int:pk>/<str:action_name>/",
        JobWorkOperationActionView.as_view(),
        name="jobwork-operation-action",
    ),
    path("", include(router.urls)),
]
