from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.core.exceptions import ValidationError

from apps.companies.views import CompanyScopedViewSet
from .models import Tax, FinancialYear
from .serializers import TaxSerializer, FinancialYearSerializer


class TaxViewSet(viewsets.ModelViewSet):
    queryset = Tax.objects.all().order_by("name")
    serializer_class = TaxSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        active = self.request.query_params.get("active")
        if active is not None:
            queryset = queryset.filter(active=active.lower() == "true")
        return queryset


class FinancialYearViewSet(CompanyScopedViewSet):
    queryset = FinancialYear.objects.all()
    serializer_class = FinancialYearSerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        company = self.get_company()
        serializer.save(company=company, created_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        fy = self.get_object()
        try:
            fy.activate(user=request.user)
        except ValidationError as e:
            return Response({"detail": e.message}, status=400)
        return Response(FinancialYearSerializer(fy).data)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        fy = self.get_object()
        try:
            fy.close(user=request.user)
        except ValidationError as e:
            return Response({"detail": e.message}, status=400)
        return Response(FinancialYearSerializer(fy).data)
