from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, BasePermission

from apps.core.company_scope import CompanyScopeMixin
from .serializers import CompanySerializer
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied
from .services.company_service import CompanyService


class IsSuperUser(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


class CompanyScopedViewSet(CompanyScopeMixin, viewsets.ModelViewSet):
    def get_company(self):
        company = getattr(self.request, "company", None)

        if not company:
            raise PermissionDenied("Company not specified or invalid")

        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")

        return company

    def get_queryset(self):
        company = self.get_company()
        qs = super().get_queryset()

        if hasattr(self.queryset.model, "company"):
            return qs.filter(company=company)

        if hasattr(self.queryset.model, "companies"):
            return qs.filter(companies=company)

        if hasattr(self.queryset.model, "usercompany"):
            return qs.filter(usercompany__company=company)

        return qs

class CompanyScopedAPIView(CompanyScopeMixin, APIView):
    def get_company(self):
        company = getattr(self.request, "company", None)

        if not company:
            raise PermissionDenied("Company not specified")

        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")

        return company

class CompanyViewSet(viewsets.ViewSet):
    # permission_classes = [IsAuthenticated, IsSuperUser]

    def get_permissions(self):
        if self.action in ["list", "retrieve"]:
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsSuperUser()]

    def list(self, request):
        companies = CompanyService.get_all_companies()
        serializer = CompanySerializer(companies, many=True)
        return Response(serializer.data)

    def retrieve(self, request, pk=None):
        company = CompanyService.get_company(pk)
        serializer = CompanySerializer(company)
        return Response(serializer.data)

    def create(self, request):
        serializer = CompanySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company = CompanyService.create_company(serializer.validated_data, created_by=request.user)
        return Response(CompanySerializer(company).data, status=status.HTTP_201_CREATED)

    def update(self, request, pk=None):
        instance = CompanyService.get_company(pk)
        serializer = CompanySerializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        company = CompanyService.update_company(pk, serializer.validated_data, updated_by=request.user)
        return Response(CompanySerializer(company).data, status=status.HTTP_200_OK)

    def destroy(self, request, pk=None):
        company = CompanyService.soft_delete_company(pk, deleted_by=request.user)
        return Response({"detail": "Company soft deleted."}, status=status.HTTP_204_NO_CONTENT)