from rest_framework import generics, permissions, status
from rest_framework.response import Response

from apps.product.product_image_serializers import ProductImageSerializer
from apps.attachments.utils import base64_to_file
from .models import ProductImage, Product
from rest_framework.exceptions import PermissionDenied

# -------------------------------
# List images by product
# -------------------------------
class ImagesListView(generics.ListAPIView):
    serializer_class = ProductImageSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_queryset(self):
        company = getattr(self.request, "company", None)
        if not company:
            raise PermissionDenied("Company not specified or invalid")

        # Check that the user belongs to this company
        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")
        # Filter by user's company
        return ProductImage.objects.filter(company=company)

class ProductImagesListView(generics.ListAPIView):
    serializer_class = ProductImageSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        product_id = self.kwargs["product_id"]
        company = self.request.headers.get("x-company-id")
        if not company:
            raise PermissionDenied("Company not specified or invalid")
        return ProductImage.objects.filter(
            product_id=product_id,
            company_id=company  # Only user's company
        ).order_by("-uploaded_at")


# -------------------------------
# Upload product image
# -------------------------------
class ProductImageUploadView(generics.CreateAPIView):
    serializer_class = ProductImageSerializer
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, *args, **kwargs):
        # file = request.FILES.get("file")
        files = request.data.get("files")
        product_id = request.data.get("product")
        caption = request.data.get("caption", "")

        try:
            product = Product.objects.get(id=product_id)
        except Product.DoesNotExist:
            return Response({"error": "Product not found or does not belong to your company."},
                            status=status.HTTP_400_BAD_REQUEST)

        for file in files:
            file_obj = base64_to_file(
                file.get("url"),
                file.get("file_name")
            )
            image = ProductImage.objects.create(
                product=product,
                image=file_obj,
                caption=caption,
                uploaded_by=request.user,
                company=product.company
            )

        # serializer = self.get_serializer(product)
        # return Response(serializer.data, status=status.HTTP_201_CREATED)
        # return Response(product, status=status.HTTP_201_CREATED)
        return Response(
            {
                "status": "success",
                "message": "Successfully uploaded",
            },
            status=status.HTTP_200_OK,
        )


class ProductImageDetailView(generics.RetrieveAPIView):
    """
    GET /api/products/images/<image_id>/
    Returns a single product image for the given company.
    """
    serializer_class = ProductImageSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_url_kwarg = 'image_id'

    def get_queryset(self):
        company_id = self.request.headers.get("x-company-id")
        if not company_id:
            raise PermissionDenied("Company not specified or invalid")

        # Only return images belonging to the company
        return ProductImage.objects.filter(company_id=company_id)

# -------------------------------
# Delete product image
# -------------------------------
class ProductImageDeleteView(generics.DestroyAPIView):
    serializer_class = ProductImageSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        company_id = self.request.headers.get("x-company-id")
        return ProductImage.objects.filter(company=company_id)