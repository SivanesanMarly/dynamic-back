# views.py
from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied
from .models import Supplier, SupplierLedger, SupplierLedgerEntry
from .serializers import SupplierLedgerEntrySerializer, SupplierSerializer, SupplierCreateSerializer
from apps.companies.views import CompanyScopedViewSet

class SupplierViewSet(CompanyScopedViewSet):
    queryset = Supplier.objects.all().order_by("name")
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["supplier_code", "name", "email", "phone"]
    ordering_fields = ["name", "supplier_code"]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")

        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")

        return Supplier.objects.filter(company=company)

    def get_serializer_class(self):
        if self.action in ["create", "update", "partial_update"]:
            return SupplierCreateSerializer
        return SupplierSerializer

    @action(detail=False, methods=["get"], url_path="next-code")
    def next_code(self, request):
        company = getattr(request, "company", None)
        if not company:
            return Response({"error": "Company not specified"}, status=400)

        prefix = company.company_prefix or "XX"
        count = Supplier.all_objects.filter(company=company).count()
        sequence = str(count + 1).zfill(3)

        return Response({"supplier_code": f"{prefix}/SC/{sequence}"})


class SupplierLedgerEntryViewSet(viewsets.ModelViewSet):
    """
    CRUD for supplier ledger entries
    """
    queryset = SupplierLedgerEntry.objects.all().order_by("entry_date", "id")
    serializer_class = SupplierLedgerEntrySerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        # Optional: auto-assign ledger if only supplier ID is provided
        supplier_id = self.request.data.get("supplier_id")
        if supplier_id:
            ledger = SupplierLedger.objects.get(supplier_id=supplier_id)
            serializer.save(ledger=ledger)
        else:
            serializer.save()
