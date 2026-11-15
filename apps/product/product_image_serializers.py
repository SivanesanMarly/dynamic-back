from rest_framework import serializers

from apps.product.serializers import ProductSerializer
from .models import ProductImage

class ProductImageSerializer(serializers.ModelSerializer):
    product_detail = ProductSerializer(source="product", read_only=True)
    class Meta:
        model = ProductImage
        fields = ["id", "product", "product_detail", "image", "thumbnail", "caption", "uploaded_at", "uploaded_by", "image_size"]
        read_only_fields = ["id", "thumbnail", "uploaded_at", "uploaded_by", "image_size"]