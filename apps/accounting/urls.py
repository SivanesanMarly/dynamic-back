from rest_framework.routers import DefaultRouter
from .views import TaxViewSet, FinancialYearViewSet

router = DefaultRouter()
router.register(r"taxes", TaxViewSet, basename="tax")
router.register(r"financial-years", FinancialYearViewSet, basename="financial-year")

urlpatterns = router.urls
