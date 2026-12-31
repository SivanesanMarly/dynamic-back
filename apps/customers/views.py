from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.companies.views import CompanyScopedViewSet
from apps.core.client_access import require_client_details_access
from .models import Customer, CustomerLedger, CustomerLedgerEntry
from .serializers import (
    CustomerSerializer, CustomerCreateSerializer,
    CustomerLedgerEntrySerializer,
)


class CustomerViewSet(CompanyScopedViewSet):
    queryset = Customer.objects.all().order_by("name")
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["customer_code", "name", "email", "phone"]
    ordering_fields = ["name", "customer_code"]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        if not self.request.user.is_superuser and not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")
        require_client_details_access(self.request, company)
        return Customer.objects.filter(company=company)

    def get_serializer_class(self):
        if self.action in ["create", "update", "partial_update"]:
            return CustomerCreateSerializer
        return CustomerSerializer

    @action(detail=False, methods=["get"], url_path="minimal")
    def minimal(self, request):
        company = getattr(request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        require_client_details_access(request, company)
        qs = Customer.objects.filter(
            company=company, status="active", is_deleted=False
        ).only("id", "name", "customer_code").order_by("name")
        return Response([
            {"id": c.id, "name": c.name, "customer_code": c.customer_code}
            for c in qs
        ])


class CustomerLedgerEntryViewSet(viewsets.ModelViewSet):
    queryset = CustomerLedgerEntry.objects.all().order_by("entry_date", "id")
    serializer_class = CustomerLedgerEntrySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        require_client_details_access(self.request, company)
        return super().get_queryset().filter(ledger__customer__company=company)

    def perform_create(self, serializer):
        require_client_details_access(self.request)
        customer_id = self.request.data.get("customer_id")
        if customer_id:
            ledger = CustomerLedger.objects.get(customer_id=customer_id)
            serializer.save(ledger=ledger)
        else:
            serializer.save()
