from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend

from apps.companies.views import CompanyScopedViewSet
from apps.core.client_access import require_client_details_access
from .models import CustomerRateMaster
from .serializers import CustomerRateMasterSerializer


def _active_qs(company, customer_id, product_id, today, exclude_pk=None):
    qs = CustomerRateMaster.objects.filter(
        company=company,
        customer_id=customer_id,
        product_id=product_id,
        effective_date__lte=today,
    ).filter(
        Q(expiry_date__isnull=True) | Q(expiry_date__gte=today)
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.order_by("-effective_date")


class CustomerRateMasterViewSet(CompanyScopedViewSet):
    queryset = CustomerRateMaster.objects.select_related(
        "customer", "product", "uom"
    ).all()
    serializer_class = CustomerRateMasterSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["customer", "product"]
    search_fields = ["customer__name", "customer__customer_code", "product__name", "product__product_code"]
    ordering_fields = ["customer__name", "product__name", "effective_date", "rate"]

    def get_queryset(self):
        require_client_details_access(self.request, getattr(self.request, "company", None))
        qs = super().get_queryset()
        params = self.request.query_params

        is_active = params.get("is_active")
        if is_active is not None:
            today = timezone.now().date()
            if is_active.lower() == "true":
                qs = qs.filter(effective_date__lte=today).filter(
                    Q(expiry_date__isnull=True) | Q(expiry_date__gte=today)
                )
            elif is_active.lower() == "false":
                qs = qs.filter(
                    Q(effective_date__gt=today) | Q(expiry_date__lt=today)
                )

        if params.get("effective_from"):
            qs = qs.filter(effective_date__gte=params["effective_from"])
        if params.get("effective_to"):
            qs = qs.filter(effective_date__lte=params["effective_to"])

        return qs

    @transaction.atomic
    def perform_create(self, serializer):
        company = self.get_company()
        require_client_details_access(self.request, company)
        new_rate = serializer.save(company=company, created_by=self.request.user)

        if self.request.data.get("deactivate_existing"):
            today = timezone.now().date()
            close_date = new_rate.effective_date - timedelta(days=1)
            _active_qs(
                company, new_rate.customer_id, new_rate.product_id, today, exclude_pk=new_rate.pk
            ).update(expiry_date=close_date)

    def perform_update(self, serializer):
        require_client_details_access(self.request, self.get_company())
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="active-rates")
    def active_rates(self, request):
        """
        GET /api/customer-rates/rates/active-rates/?customer=<id>&product=<id>[&exclude=<id>]
        """
        company = self.get_company()
        require_client_details_access(request, company)
        customer_id = request.query_params.get("customer")
        product_id = request.query_params.get("product")

        if not customer_id or not product_id:
            return Response({"detail": "customer and product query params are required."}, status=400)

        today = timezone.now().date()
        exclude_pk = request.query_params.get("exclude") or None

        qs = _active_qs(company, customer_id, product_id, today, exclude_pk=exclude_pk).select_related(
            "customer", "product", "uom"
        )
        serializer = CustomerRateMasterSerializer(qs, many=True)
        return Response(serializer.data)
