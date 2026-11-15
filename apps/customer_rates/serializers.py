from rest_framework import serializers
from django.utils import timezone
from .models import CustomerRateMaster


class CustomerRateMasterSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    customer_code = serializers.CharField(source="customer.customer_code", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_name = serializers.CharField(source="uom.name", read_only=True)
    uom_symbol = serializers.CharField(source="uom.code", read_only=True)
    is_currently_active = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = CustomerRateMaster
        fields = [
            "id",
            "customer", "customer_name", "customer_code",
            "product", "product_name", "product_code",
            "uom", "uom_name", "uom_symbol",
            "rate", "minimum_order_quantity",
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
        return data
