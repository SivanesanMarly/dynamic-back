from rest_framework import serializers

from apps.accounting.models import Tax
from apps.accounting.serializers import TaxSerializer
from .models import Product, ProductCategory, ProductImage, ProductMinimumStock, ProductSample, ProductSampleImage, ProductUOM, UnitOfMeasure

class UnitOfMeasureSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitOfMeasure
        fields = ["id", "name", "code", "is_weight_based"]

class ProductUOMSerializer(serializers.ModelSerializer):
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    uom_name = serializers.CharField(source="uom.name", read_only=True)

    class Meta:
        model = ProductUOM
        fields = [
            "id",
            "product",
            "uom",
            "uom_code",
            "uom_name",
            "conversion_factor",
            "weight_grams",
            "is_primary",
        ]

    def validate(self, attrs):
        product = attrs.get("product") or (self.instance.product if self.instance else None)
        uom = attrs.get("uom") or (self.instance.uom if self.instance else None)
        is_primary = attrs.get("is_primary", getattr(self.instance, "is_primary", False))

        if is_primary and product:
            qs = ProductUOM.objects.filter(product=product, is_primary=True)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    {"is_primary": "A primary UOM already exists for this product."}
                )

        cf = attrs.get("conversion_factor", getattr(self.instance, "conversion_factor", None))
        if cf is not None and cf <= 0:
            raise serializers.ValidationError(
                {"conversion_factor": "Conversion factor must be greater than zero."}
            )

        wg = attrs.get("weight_grams", getattr(self.instance, "weight_grams", None))
        if wg is not None and wg < 0:
            raise serializers.ValidationError(
                {"weight_grams": "Weight in grams cannot be negative."}
            )

        return attrs


class ProductMinimumStockSerializer(serializers.ModelSerializer):
    uom_name = serializers.CharField(source="uom.name", read_only=True)

    class Meta:
        model = ProductMinimumStock
        fields = ["id", "product", "uom", "uom_name", "quantity"]


class ProductCategorySerializer(serializers.ModelSerializer):
    children = serializers.SerializerMethodField(read_only=True)
    parent_name = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ProductCategory
        fields = ["id", "name", "parent", "parent_name", "prefix", "children"]

    def get_children(self, obj):
        children = obj.children.all()
        return ProductCategorySerializer(children, many=True).data

    def get_parent_name(self, obj):
        return obj.parent.name if obj.parent else None


class ProductImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductImage
        fields = ["id", "image", "caption", "thumbnail"]

class ProductSerializer(serializers.ModelSerializer):
    images = ProductImageSerializer(many=True, read_only=True)
    latest_image = serializers.SerializerMethodField()
    uploaded_images = serializers.ListField(
        child=serializers.ImageField(),
        write_only=True,
        required=False
    )
    category_detail = serializers.SerializerMethodField(read_only=True)
    taxes_detail = TaxSerializer(source="taxes", many=True, read_only=True)
    product_type_display = serializers.SerializerMethodField()
    taxes = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Tax.objects.filter(active=True),
        required=False
    )
    uom_conversions = ProductUOMSerializer(many=True, read_only=True)
    minimum_stocks = ProductMinimumStockSerializer(many=True, read_only=True)

    class Meta:
        model = Product
        fields = [
            "id",
            "product_code",
            "name",
            "category",
            "category_detail",
            "product_type",
            "product_type_display",
            "yarn_count",
            "ply",
            "twist",
            "composition",
            "quality",
            "shade",
            "base_uom",
            "is_stock_item",
            "batch_tracking",
            "purchase_price",
            "selling_price",
            "taxes",
            "taxes_detail",
            "tally_ledger_name",
            "remarks",
            "images",
            "uploaded_images",
            "latest_image",
            "uom_conversions",
            "minimum_stocks",
        ]
    def get_latest_image(self, obj):
        latest = obj.images.order_by("-id").first()  # or "-created_at" if available
        return ProductImageSerializer(latest).data if latest else None

    def get_category_detail(self, obj):
        return ProductCategorySerializer(obj.category).data if obj.category else None
    def get_product_type_display(self, obj):
        return obj.get_product_type_display()  # Django built-in method

    def create(self, validated_data):
        request = self.context.get("request")
        uploaded_images = validated_data.pop("uploaded_images", [])
        taxes = validated_data.pop("taxes", [])
        company = getattr(request, "company", None)
        if company:
            validated_data["company"] = company
        product = super().create(validated_data)

        # set taxes
        product.taxes.set(taxes)

        # create images
        for image in uploaded_images:
            ProductImage.objects.create(product=product, image=image)

        return product

    def update(self, instance, validated_data):
        request = self.context.get("request")
        uploaded_images = validated_data.pop("uploaded_images", [])
        taxes = validated_data.pop("taxes", None)
        company = getattr(request, "company", None)
        if company:
            instance.company = company
        instance = super().update(instance, validated_data)

        # update taxes only if provided
        if taxes is not None:
            instance.taxes.set(taxes)

        # add new images
        for image in uploaded_images:
            ProductImage.objects.create(product=instance, image=image)

        return instance

class ProductSampleImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductSampleImage
        fields = ["id", "image", "caption"]


class ProductSampleSerializer(serializers.ModelSerializer):
    images = ProductSampleImageSerializer(many=True, read_only=True)
    uploaded_images = serializers.ListField(
        child=serializers.ImageField(), write_only=True, required=False
    )

    class Meta:
        model = ProductSample
        fields = [
            "id",
            "product",
            "batch",
            "sample_number",
            "sample_date",
            "quantity",
            "uom",
            "strength",
            "elongation",
            "cv_percent",
            "status",
            "remarks",
            "images",
            "uploaded_images",
        ]
        read_only_fields = ["id", "company", "sample_date", "images"]

    def create(self, validated_data):
        uploaded_images = validated_data.pop("uploaded_images", [])
        request = self.context.get("request")
        if request and hasattr(request.user, "company"):
            validated_data["company"] = request.user.company

        sample = super().create(validated_data)

        for image in uploaded_images:
            ProductSampleImage.objects.create(sample=sample, image=image)

        return sample

    def update(self, instance, validated_data):
        uploaded_images = validated_data.pop("uploaded_images", [])
        instance = super().update(instance, validated_data)

        for image in uploaded_images:
            ProductSampleImage.objects.create(sample=instance, image=image)

        return instance
