from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Q

from apps.companies.views import CompanyScopedViewSet
from .models import SupplierRateMaster
from .serializers import SupplierRateMasterSerializer


def _active_qs(company, supplier_id, product_id, today, exclude_pk=None):
    """Return queryset of currently active rates for a supplier+product."""
    qs = SupplierRateMaster.objects.filter(
        company=company,
        supplier_id=supplier_id,
        product_id=product_id,
        effective_date__lte=today,
    ).filter(
        Q(expiry_date__isnull=True) | Q(expiry_date__gte=today)
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.order_by("-effective_date")


class SupplierRateMasterViewSet(CompanyScopedViewSet):
    queryset = SupplierRateMaster.objects.select_related(
        "supplier", "product"
    ).prefetch_related("tiers__uom").all()
    serializer_class = SupplierRateMasterSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["supplier", "product"]
    search_fields = ["supplier__name", "supplier__supplier_code", "product__name", "product__product_code"]
    ordering_fields = ["supplier__name", "product__name", "effective_date", "rate"]

    def get_queryset(self):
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
        new_rate = serializer.save(company=company, created_by=self.request.user)

        # If the caller requested it, close all overlapping active rates by setting
        # their expiry_date to (new_rate.effective_date - 1 day).
        if self.request.data.get("deactivate_existing"):
            today = timezone.now().date()
            close_date = new_rate.effective_date - timedelta(days=1)
            _active_qs(
                company, new_rate.supplier_id, new_rate.product_id, today, exclude_pk=new_rate.pk
            ).update(expiry_date=close_date)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="active-rates")
    def active_rates(self, request):
        """
        GET /api/supplier-rates/rates/active-rates/?supplier=<id>&product=<id>[&exclude=<id>]
        Returns currently-active rates for the supplier+product pair.
        Pass exclude=<rate_id> to omit the rate being edited.
        """
        supplier_id = request.query_params.get("supplier")
        product_id = request.query_params.get("product")

        if not supplier_id or not product_id:
            return Response({"detail": "supplier and product query params are required."}, status=400)

        today = timezone.now().date()
        company = self.get_company()
        exclude_pk = request.query_params.get("exclude") or None

        qs = _active_qs(company, supplier_id, product_id, today, exclude_pk=exclude_pk).select_related(
            "supplier", "product"
        ).prefetch_related("tiers__uom")
        serializer = SupplierRateMasterSerializer(qs, many=True)
        return Response(serializer.data)
