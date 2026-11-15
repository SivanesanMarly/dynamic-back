from rest_framework import serializers
from .models import Customer, CustomerAddress, CustomerContact, CustomerLedger, CustomerLedgerEntry


class CustomerContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerContact
        fields = ["id", "name", "designation", "email", "phone", "is_primary"]


class CustomerAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerAddress
        fields = [
            "id", "address_type", "name",
            "address_line1", "address_line2",
            "city", "state", "country", "postal_code",
            "gst_no", "is_default",
        ]


class CustomerLedgerEntrySerializer(serializers.ModelSerializer):
    entry_type_display = serializers.CharField(source="get_entry_type_display", read_only=True)
    customer_id = serializers.IntegerField(write_only=True, required=False)

    class Meta:
        model = CustomerLedgerEntry
        fields = [
            "id", "ledger", "customer_id",
            "entry_type", "entry_type_display",
            "reference_id", "reference_number",
            "entry_date", "description",
            "debit_amount", "credit_amount",
        ]


class CustomerLedgerSerializer(serializers.ModelSerializer):
    current_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    entries = CustomerLedgerEntrySerializer(many=True, read_only=True)

    class Meta:
        model = CustomerLedger
        fields = ["id", "opening_balance", "current_balance", "entries"]


class CustomerSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    contacts = CustomerContactSerializer(many=True, read_only=True)
    ledger = CustomerLedgerSerializer(read_only=True)
    addresses = CustomerAddressSerializer(many=True)

    class Meta:
        model = Customer
        fields = [
            "id", "customer_code", "name", "legal_name",
            "email", "phone", "website",
            "is_tax_registered", "tax_number",
            "credit_limit", "payment_terms_days",
            "status", "status_display",
            "notes", "contacts", "ledger", "addresses",
        ]


class CustomerCreateSerializer(serializers.ModelSerializer):
    contacts = CustomerContactSerializer(many=True, required=False)
    addresses = CustomerAddressSerializer(many=True, required=False)

    class Meta:
        model = Customer
        fields = [
            "customer_code", "name", "legal_name",
            "email", "phone", "website",
            "is_tax_registered", "tax_number",
            "credit_limit", "payment_terms_days",
            "status", "notes",
            "contacts", "addresses",
        ]

    def validate_addresses(self, value):
        defaults = {}
        has_billing = False
        for addr in value:
            addr_type = addr.get("address_type")
            if addr_type == "billing":
                has_billing = True
            if addr.get("is_default"):
                if defaults.get(addr_type):
                    raise serializers.ValidationError(f"Only one default allowed for {addr_type}")
                defaults[addr_type] = True
        if not has_billing:
            raise serializers.ValidationError("At least one billing address is required")
        return value

    def create(self, validated_data):
        request = self.context.get("request")
        contacts_data = validated_data.pop("contacts", [])
        addresses_data = validated_data.pop("addresses", [])
        company = getattr(request, "company", None)

        customer = Customer.objects.create(**validated_data, company=company)

        for contact in contacts_data:
            CustomerContact.objects.create(customer=customer, **contact)

        for addr in addresses_data:
            if addr.get("is_default"):
                CustomerAddress.objects.filter(
                    customer=customer,
                    address_type=addr.get("address_type"),
                    is_default=True
                ).update(is_default=False)
            CustomerAddress.objects.create(customer=customer, **addr)

        # Signal handles CustomerLedger creation — do NOT create it here
        return customer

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

        if contacts_data is not None:
            instance.contacts.all().delete()
            for contact in contacts_data:
                CustomerContact.objects.create(customer=instance, **contact)

        if addresses_data is not None:
            instance.addresses.all().delete()
            for addr in addresses_data:
                if addr.get("is_default"):
                    CustomerAddress.objects.filter(
                        customer=instance,
                        address_type=addr.get("address_type"),
                        is_default=True
                    ).update(is_default=False)
                CustomerAddress.objects.create(customer=instance, **addr)

        return instance
