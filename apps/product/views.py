# samples/views.py
from rest_framework import viewsets, permissions
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView
from rest_framework.response import Response

from apps.companies.views import CompanyScopedViewSet
from .models import Product, ProductCategory, ProductMinimumStock, ProductSample, ProductUOM, UnitOfMeasure
from .serializers import ProductCategorySerializer, ProductMinimumStockSerializer, ProductSampleSerializer, ProductSerializer, ProductUOMSerializer, UnitOfMeasureSerializer

class UnitOfMeasureViewSet(viewsets.ModelViewSet):
    """
    CRUD for Units of Measure (UOM)
    """
    queryset = UnitOfMeasure.objects.all()
    serializer_class = UnitOfMeasureSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ["name", "code"]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")
        return UnitOfMeasure.objects.filter(company=company)

    def perform_create(self, serializer):
        company = getattr(self.request, "company", None)
        serializer.save(company=company)


class ProductCategoryViewSet(viewsets.ModelViewSet):
    """
    CRUD for Product Categories with hierarchy
    """
    queryset = ProductCategory.objects.all()
    serializer_class = ProductCategorySerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ["name"]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")
        return ProductCategory.objects.filter(company=company)

    def perform_create(self, serializer):
        company = getattr(self.request, "company", None)
        serializer.save(company=company)

class ProductTypesAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        choices = [
            {"value": key, "label": label}
            for key, label in (
                ("raw", "Raw Material"),
                ("semi", "Semi Finished"),
                ("finished", "Finished Yarn"),
                ("packing", "Packing Material"),
                ("waste", "Waste"),
            )
        ]
        return Response(choices)

class ProductViewSet(CompanyScopedViewSet):
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ["name", "product_code"]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")

        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")

        return Product.objects.filter(company=company)

    @action(detail=False, methods=["get"], url_path="next-code")
    def next_code(self, request):
        company = getattr(request, "company", None)
        if not company:
            return Response({"error": "Company not specified"}, status=400)

        prefix = company.company_prefix or "XX"
        count = Product.all_objects.filter(company=company).count()
        sequence = str(count + 1).zfill(3)

        return Response({"product_code": f"{prefix}/IC/{sequence}"})

class ProductUOMViewSet(viewsets.ModelViewSet):
    """
    CRUD for per-product UOM conversions (weight + factor).

    Filter by product:  GET /product-uoms/?product=<id>
    """
    serializer_class = ProductUOMSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")
        qs = ProductUOM.objects.filter(company=company).select_related("uom", "product")
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        return qs

    def perform_create(self, serializer):
        company = getattr(self.request, "company", None)
        serializer.save(company=company)


class ProductMinimumStockViewSet(viewsets.ModelViewSet):
    """
    CRUD for per-product minimum stock levels.
    Filter by product:  GET /product-minimum-stocks/?product=<id>
    """
    serializer_class = ProductMinimumStockSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = ProductMinimumStock.objects.select_related("uom", "product")
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        return qs


class ProductSampleViewSet(viewsets.ModelViewSet):
    """
    Full CRUD for ProductSample with multiple image upload.
    """
    serializer_class = ProductSampleSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        # Restrict samples to the user's company
        return ProductSample.objects.filter(company=self.request.user.company)
