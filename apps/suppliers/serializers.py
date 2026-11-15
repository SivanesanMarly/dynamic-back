# serializers.py
from rest_framework import serializers
from .models import Supplier, SupplierAddress, SupplierContact, SupplierLedger, SupplierLedgerEntry

class SupplierContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierContact
        fields = ["id", "name", "designation", "email", "phone", "is_primary"]

class SupplierLedgerEntrySerializer(serializers.ModelSerializer):
    entry_type_display = serializers.CharField(source="get_entry_type_display", read_only=True)

    class Meta:
        model = SupplierLedgerEntry
        fields = ["id", "entry_type", "entry_type_display", "reference_id", "reference_number", "entry_date", "description", "debit_amount", "credit_amount"]

class SupplierLedgerSerializer(serializers.ModelSerializer):
    current_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    entries = SupplierLedgerEntrySerializer(many=True, read_only=True)

    class Meta:
        model = SupplierLedger
        fields = ["id", "opening_balance", "current_balance", "entries"]

class SupplierAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierAddress
        fields = [
            "id",
            "address_type",
            "name",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "country",
            "postal_code",
            "gst_no",
            "is_default"
        ]

class SupplierSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    contacts = SupplierContactSerializer(many=True, read_only=True)
    ledger = SupplierLedgerSerializer(read_only=True)
    addresses = SupplierAddressSerializer(many=True)
    class Meta:
        model = Supplier
        fields = [
            "id", "supplier_code", "name", "legal_name",
            "email", "phone", "website",
            "is_tax_registered", "tax_number",
            "bank_name", "bank_account_number", "bank_ifsc_swift",
            "credit_limit", "payment_terms_days", "status", "status_display",
            "notes", "contacts", "ledger", "addresses"
        ]

class SupplierCreateSerializer(serializers.ModelSerializer):
    contacts = SupplierContactSerializer(many=True, required=False)
    addresses = SupplierAddressSerializer(many=True, required=False)

    class Meta:
        model = Supplier
        fields = [
            "supplier_code", "name", "legal_name",
            "email", "phone", "website",
            "is_tax_registered", "tax_number",
            "bank_name", "bank_account_number", "bank_ifsc_swift",
            "credit_limit", "payment_terms_days", "status", "notes",
            "contacts",
            "addresses"
        ]

    # ✅ ADD HERE
    def validate_addresses(self, value):
        defaults = {}
        has_billing = False

        for addr in value:
            addr_type = addr.get("address_type")

            if addr_type == "billing":
                has_billing = True

            if addr.get("is_default"):
                if defaults.get(addr_type):
                    raise serializers.ValidationError(
                        f"Only one default allowed for {addr_type}"
                    )
                defaults[addr_type] = True

        if not has_billing:
            raise serializers.ValidationError("At least one billing address is required")

        return value

    def create(self, validated_data):
        request = self.context.get("request")
        contacts_data = validated_data.pop("contacts", [])
        addresses_data = validated_data.pop("addresses", [])
        company = getattr(request, "company", None)

        # Create the supplier
        supplier = Supplier.objects.create(**validated_data, company=company)

        # Create contacts
        for contact in contacts_data:
            SupplierContact.objects.create(
                supplier=supplier,
                **contact
            )

        # Create addresses
        for addr in addresses_data:
            is_default = addr.get("is_default", False)
            address_type = addr.get("address_type")

            if is_default:
                SupplierAddress.objects.filter(
                    supplier=supplier,
                    address_type=address_type,
                    is_default=True
                ).update(is_default=False)

            SupplierAddress.objects.create(
                supplier=supplier,
                **addr
            )

        # Automatically create ledger
        SupplierLedger.objects.create(
            supplier=supplier,
            opening_balance=0  # or you can make this a field in the serializer
        )

        return supplier

    def update(self, instance, validated_data):
        request = self.context.get("request")
        contacts_data = validated_data.pop("contacts", None)
        addresses_data = validated_data.pop("addresses", None)
        company = getattr(request, "company", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        if company:
            instance.company = company
        instance.save()

        # Update contacts
        if contacts_data is not None:
            instance.contacts.all().delete()
            for contact in contacts_data:
                SupplierContact.objects.create(supplier=instance, **contact)

        # Update addresses
        if addresses_data is not None:
            instance.addresses.all().delete()

            for addr in addresses_data:
                is_default = addr.get("is_default", False)
                address_type = addr.get("address_type")

                if is_default:
                    SupplierAddress.objects.filter(
                        supplier=instance,
                        address_type=address_type,
                        is_default=True
                    ).update(is_default=False)

                SupplierAddress.objects.create(
                    supplier=instance,
                    **addr
                )

        return instance


# serializers.py
class SupplierLedgerEntrySerializer(serializers.ModelSerializer):
    entry_type_display = serializers.CharField(source="get_entry_type_display", read_only=True)
    supplier_id = serializers.IntegerField(write_only=True, required=False)

    class Meta:
        model = SupplierLedgerEntry
        fields = [
            "id",
            "ledger",
            "supplier_id",
            "entry_type",
            "entry_type_display",
            "reference_id",
            "reference_number",
            "entry_date",
            "description",
            "debit_amount",
            "credit_amount",
        ]
