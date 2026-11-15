from rest_framework import serializers
from django.utils import timezone
from .models import SupplierRateMaster, SupplierRateTier


class SupplierRateTierSerializer(serializers.ModelSerializer):
    uom_name = serializers.CharField(source="uom.name", read_only=True)
    uom_symbol = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = SupplierRateTier
        fields = ["id", "from_qty", "to_qty", "rate", "uom", "uom_name", "uom_symbol"]


class SupplierRateMasterSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    supplier_code = serializers.CharField(source="supplier.supplier_code", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    is_currently_active = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    tiers = SupplierRateTierSerializer(many=True, required=False)

    class Meta:
        model = SupplierRateMaster
        fields = [
            "id",
            "supplier", "supplier_name", "supplier_code",
            "product", "product_name", "product_code",
            "tiers",
            "is_active",
            "effective_date", "expiry_date",
            "notes", "is_currently_active",
            "created_by_name", "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_is_currently_active(self, obj):
        if not obj.is_active:
            return False
        today = timezone.now().date()
        if obj.effective_date > today:
            return False
        if obj.expiry_date and obj.expiry_date < today:
            return False
        return True

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None

    def validate(self, data):
        effective_date = data.get("effective_date")
        expiry_date = data.get("expiry_date")
        if effective_date and expiry_date and expiry_date < effective_date:
            raise serializers.ValidationError(
                {"expiry_date": "Expiry date must be on or after the effective date."}
            )
        if not self.partial and not data.get("tiers"):
            raise serializers.ValidationError({"tiers": "At least one rate tier is required."})
        return data

    def create(self, validated_data):
        tiers_data = validated_data.pop("tiers", [])
        instance = super().create(validated_data)
        for tier in tiers_data:
            SupplierRateTier.objects.create(rate_master=instance, **tier)
        return instance

    def update(self, instance, validated_data):
        tiers_data = validated_data.pop("tiers", None)
        instance = super().update(instance, validated_data)
        if tiers_data is not None:
            instance.tiers.all().delete()
            for tier in tiers_data:
                SupplierRateTier.objects.create(rate_master=instance, **tier)
        return instance
