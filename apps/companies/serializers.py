from rest_framework import serializers
from .models import Address, Company

class AddressSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False)  # for updates
    class Meta:
        model = Address
        fields = [
            "id",
            "name",
            "type",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
            "is_default",
            "gst_no",
        ]

class CompanySerializer(serializers.ModelSerializer):
    addresses = AddressSerializer(many=True, required=False)
    billing_address = serializers.SerializerMethodField()
    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "company_prefix",
            "gst_no",
            "email",
            "phone",
            "email_purchase_order",
            "email_proforma_invoice",
            "email_sales_invoice",
            "email_delivery",
            "is_active",
            "is_default",
            "created_at",
            "updated_at",
            "addresses",
            "billing_address",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_billing_address(self, obj):
        address = obj.addresses.filter(type='billing', is_default=True).first()
        return AddressSerializer(address).data if address else None

    def create(self, validated_data):
        """
        Creation is handled by the service layer.
        This method is optional if using CompanyService in views.
        """
        return validated_data

    def update(self, instance, validated_data):
        """
        Updates are handled by the service layer.
        This method is optional if using CompanyService in views.
        """
        return validated_data