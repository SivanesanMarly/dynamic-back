from rest_framework import serializers
from django.utils import timezone
from decimal import Decimal

from .models import (
    CustomerItemRate,
    SalesInvoice, SalesInvoiceItem, SalesInvoiceCharge,
    SalesOrder, SalesOrderItem, SalesOrderCharge,
    ProformaInvoice, ProformaInvoiceItem, ProformaInvoiceCharge,
)
from apps.accounting.models import Tax


# ─────────────────────────────────────────────────────────────
# Customer Item Rate
# ─────────────────────────────────────────────────────────────
class CustomerItemRateSerializer(serializers.ModelSerializer):
    customer_name  = serializers.CharField(source="customer.name", read_only=True)
    customer_code  = serializers.CharField(source="customer.customer_code", read_only=True)
    product_name   = serializers.CharField(source="product.name", read_only=True)
    product_code   = serializers.CharField(source="product.product_code", read_only=True)
    uom_code       = serializers.CharField(source="uom.code", read_only=True)
    status_label   = serializers.CharField(read_only=True)

    class Meta:
        model  = CustomerItemRate
        fields = [
            "id",
            "customer", "customer_name", "customer_code",
            "product",  "product_name",  "product_code",
            "uom",      "uom_code",
            "rate",
            "effective_from", "effective_to",
            "remarks",
            "status_label",
            "created_at", "updated_at",
        ]

    def validate(self, data):
        effective_from = data.get("effective_from") or (self.instance.effective_from if self.instance else None)
        effective_to   = data.get("effective_to")   or (self.instance.effective_to if self.instance else None)
        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                {"effective_to": "End date must be on or after start date."}
            )
        return data

    def create(self, validated_data):
        request = self.context.get("request")
        company = getattr(request, "company", None)
        return CustomerItemRate.objects.create(**validated_data, company=company)

    def update(self, instance, validated_data):
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        return instance


# ─────────────────────────────────────────────────────────────
# Sales Invoice Item
# ─────────────────────────────────────────────────────────────
class SalesInvoiceItemSerializer(serializers.ModelSerializer):
    product_name    = serializers.CharField(source="product.name", read_only=True)
    product_code    = serializers.CharField(source="product.product_code", read_only=True)
    uom_code        = serializers.CharField(source="uom.code", read_only=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    rate_source_display = serializers.CharField(source="get_rate_source_display", read_only=True)
    taxes           = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Tax.objects.all(), required=False
    )

    class Meta:
        model  = SalesInvoiceItem
        fields = [
            "id", "sales_invoice",
            "product",  "product_name", "product_code",
            "uom",      "uom_code",
            "quantity",
            "rate",
            "rate_source", "rate_source_display",
            "discount_percent",
            "amount",
            "taxes",
            "tax_amount",
            "remarks",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "num_boxes", "customer_product_code", "customer_po_number",
        ]
        read_only_fields = ["sales_invoice", "amount", "tax_amount"]


# ─────────────────────────────────────────────────────────────
# Sales Invoice Charge
# ─────────────────────────────────────────────────────────────
class SalesInvoiceChargeSerializer(serializers.ModelSerializer):
    taxes = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Tax.objects.all(), required=False
    )

    class Meta:
        model  = SalesInvoiceCharge
        fields = [
            "id", "name", "charge_type", "calculation_type",
            "rate", "amount", "taxable", "taxes",
            "tax_amount", "total_amount",
        ]
        read_only_fields = ["amount", "tax_amount", "total_amount"]


class UpdateInvoiceItemSerializer(serializers.ModelSerializer):
    """Allows updating only the permitted item-level fields after dispatch."""
    class Meta:
        model  = SalesInvoiceItem
        fields = ["id", "num_boxes", "customer_product_code", "customer_po_number"]


class UpdateInvoiceSerializer(serializers.Serializer):
    """Partial update serializer: header remarks + per-item editable fields."""
    remarks = serializers.CharField(required=False, allow_blank=True)
    items   = UpdateInvoiceItemSerializer(many=True, required=False)


# ─────────────────────────────────────────────────────────────
# Sales Invoice (read)
# ─────────────────────────────────────────────────────────────
class SalesInvoiceSerializer(serializers.ModelSerializer):
    items              = SalesInvoiceItemSerializer(many=True, read_only=True)
    charges            = SalesInvoiceChargeSerializer(many=True, read_only=True)
    customer_code      = serializers.CharField(source="customer.customer_code", read_only=True)
    status_display     = serializers.CharField(source="get_status_display", read_only=True)
    posted_by_name     = serializers.CharField(source="posted_by.get_full_name", read_only=True)
    cancelled_by_name  = serializers.CharField(source="cancelled_by.get_full_name", read_only=True)
    tax_breakdown      = serializers.SerializerMethodField()

    def get_tax_breakdown(self, obj):
        totals: dict = {}
        for item in obj.items.prefetch_related("taxes").all():
            base = item.amount or Decimal("0")
            for tax in item.taxes.all():
                key = tax.id
                if key not in totals:
                    totals[key] = {"id": tax.id, "name": tax.name, "rate": str(tax.rate), "amount": Decimal("0")}
                totals[key]["amount"] += (base * tax.rate / 100).quantize(Decimal("0.01"))
        for charge in obj.charges.prefetch_related("taxes").filter(taxable=True).all():
            base = charge.amount or Decimal("0")
            for tax in charge.taxes.all():
                key = tax.id
                if key not in totals:
                    totals[key] = {"id": tax.id, "name": tax.name, "rate": str(tax.rate), "amount": Decimal("0")}
                if charge.charge_type == "addition":
                    totals[key]["amount"] += (base * tax.rate / 100).quantize(Decimal("0.01"))
                else:
                    totals[key]["amount"] -= (base * tax.rate / 100).quantize(Decimal("0.01"))
        return [
            {**v, "amount": str(v["amount"])}
            for v in totals.values() if v["amount"] != 0
        ]

    class Meta:
        model  = SalesInvoice
        fields = [
            "id", "invoice_number", "invoice_date", "due_date",
            "customer", "customer_code", "customer_name", "customer_address", "customer_gstin",
            "status", "status_display",
            "subtotal", "discount_amount", "tax_total", "charges_total", "round_off", "grand_total",
            "tax_breakdown",
            "remarks",
            "posted_by", "posted_by_name", "posted_at",
            "cancelled_by", "cancelled_by_name", "cancelled_at",
            "items", "charges",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "invoice_number", "customer_name", "customer_address", "customer_gstin",
            "subtotal", "tax_total", "charges_total", "grand_total",
            "posted_by", "posted_at", "cancelled_by", "cancelled_at",
        ]


# ─────────────────────────────────────────────────────────────
# Sales Invoice (write — create + update)
# ─────────────────────────────────────────────────────────────
class SalesInvoiceWriteSerializer(serializers.ModelSerializer):
    items   = SalesInvoiceItemSerializer(many=True)
    charges = SalesInvoiceChargeSerializer(many=True, required=False)

    class Meta:
        model  = SalesInvoice
        fields = [
            "invoice_date", "due_date",
            "customer", "discount_amount", "round_off", "remarks",
            "items", "charges",
        ]

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one item is required.")
        for item in value:
            if item.get("quantity", 0) <= 0:
                raise serializers.ValidationError("Item quantity must be greater than zero.")
            if item.get("rate", 0) < 0:
                raise serializers.ValidationError("Item rate cannot be negative.")
        return value

    def _save_items(self, invoice, items_data):
        invoice.items.all().delete()
        for item_data in items_data:
            item_data.pop("sales_invoice", None)
            taxes = item_data.pop("taxes", [])
            item = SalesInvoiceItem.objects.create(sales_invoice=invoice, **item_data)
            if taxes:
                item.taxes.set(taxes)

    def _save_charges(self, invoice, charges_data):
        invoice.charges.all().delete()
        for ch in charges_data:
            taxes = ch.pop("taxes", [])
            charge = SalesInvoiceCharge.objects.create(sales_invoice=invoice, **ch)
            if taxes:
                charge.taxes.set(taxes)

    def create(self, validated_data):
        request      = self.context.get("request")
        company      = getattr(request, "company", None)
        items_data   = validated_data.pop("items", [])
        charges_data = validated_data.pop("charges", [])

        invoice = SalesInvoice.objects.create(**validated_data, company=company)
        self._save_items(invoice, items_data)
        self._save_charges(invoice, charges_data)
        invoice.recompute_totals()
        return invoice

    def update(self, instance, validated_data):
        if instance.status not in ("draft", "confirmed"):
            from rest_framework.exceptions import ValidationError
            raise ValidationError("Only draft or confirmed invoices can be edited.")

        items_data   = validated_data.pop("items", None)
        charges_data = validated_data.pop("charges", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()

        if items_data is not None:
            self._save_items(instance, items_data)
        if charges_data is not None:
            self._save_charges(instance, charges_data)
        instance.recompute_totals()
        return instance


# ─────────────────────────────────────────────────────────────
# Sales Order Charge
# ─────────────────────────────────────────────────────────────
class SalesOrderChargeSerializer(serializers.ModelSerializer):
    class Meta:
        model  = SalesOrderCharge
        fields = ["id", "name", "charge_type", "calculation_type", "rate", "amount"]
        read_only_fields = ["amount"]


# ─────────────────────────────────────────────────────────────
# Sales Order Item
# ─────────────────────────────────────────────────────────────
class SalesOrderItemSerializer(serializers.ModelSerializer):
    item_name         = serializers.CharField(source="item.name", read_only=True)
    item_code         = serializers.CharField(source="item.product_code", read_only=True)
    uom_code          = serializers.CharField(source="uom.code", read_only=True)
    item_variant_name = serializers.CharField(source="item_variant.variant_name", read_only=True)
    item_variant_code = serializers.CharField(source="item_variant.variant_code", read_only=True)
    rate_source_display = serializers.CharField(source="get_rate_source_display", read_only=True)

    class Meta:
        model  = SalesOrderItem
        fields = [
            "id",
            "item", "item_name", "item_code",
            "item_variant", "item_variant_name", "item_variant_code",
            "quantity",
            "uom", "uom_code",
            "rate", "rate_source", "rate_source_display",
            "amount",
            "remarks",
        ]
        read_only_fields = ["amount"]


# ─────────────────────────────────────────────────────────────
# Sales Order (read)
# ─────────────────────────────────────────────────────────────
class SalesOrderSerializer(serializers.ModelSerializer):
    items                   = SalesOrderItemSerializer(many=True, read_only=True)
    charges                 = SalesOrderChargeSerializer(many=True, read_only=True)
    tax_ids                 = serializers.PrimaryKeyRelatedField(source='taxes', many=True, read_only=True)
    tax_details             = serializers.SerializerMethodField()
    customer_name           = serializers.CharField(source="customer.name", read_only=True)
    customer_code           = serializers.CharField(source="customer.customer_code", read_only=True)
    sales_staff_name        = serializers.CharField(source="sales_staff.name", read_only=True)
    sales_staff_designation = serializers.CharField(source="sales_staff.designation", read_only=True)
    status_display          = serializers.CharField(source="get_status_display", read_only=True)
    priority_display        = serializers.CharField(source="get_priority_display", read_only=True)
    approved_by_name        = serializers.SerializerMethodField()
    rejected_by_name        = serializers.SerializerMethodField()
    created_by_name         = serializers.SerializerMethodField()

    class Meta:
        model  = SalesOrder
        fields = [
            "id", "order_number",
            "customer", "customer_name", "customer_code",
            "order_date", "delivery_date",
            "status", "status_display",
            "priority", "priority_display",
            "customer_po_ref",
            "sales_staff", "sales_staff_name", "sales_staff_designation",
            "remarks_customer", "remarks_sales_team",
            "total_amount", "tax_ids", "tax_details", "tax_total", "charges_total", "round_off", "grand_total",
            "approved_by", "approved_by_name", "approved_at", "approval_remarks",
            "rejected_by", "rejected_by_name", "rejected_at", "rejection_reason",
            "created_by", "created_by_name", "created_at",
            "updated_at",
            "items", "charges",
        ]
        read_only_fields = [
            "order_number", "order_date",
            "total_amount", "tax_total", "charges_total", "grand_total",
            "approved_by", "approved_at",
            "rejected_by", "rejected_at",
        ]

    def get_tax_details(self, obj):
        return [
            {"id": t.id, "name": t.name, "tax_type": t.tax_type, "rate": str(t.rate)}
            for t in obj.taxes.all()
        ]

    def get_approved_by_name(self, obj):
        if obj.approved_by:
            return obj.approved_by.get_full_name() or obj.approved_by.username
        return None

    def get_rejected_by_name(self, obj):
        if obj.rejected_by:
            return obj.rejected_by.get_full_name() or obj.rejected_by.username
        return None

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


# ─────────────────────────────────────────────────────────────
# Sales Order (write — create + update)
# ─────────────────────────────────────────────────────────────
class SalesOrderWriteSerializer(serializers.ModelSerializer):
    items   = SalesOrderItemSerializer(many=True)
    tax_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Tax.objects.filter(active=True),
        source='taxes', required=False, default=list,
    )
    charges = SalesOrderChargeSerializer(many=True, required=False, default=list)

    class Meta:
        model  = SalesOrder
        fields = [
            "id", "order_number",
            "customer", "delivery_date", "priority",
            "customer_po_ref", "sales_staff",
            "remarks_customer", "remarks_sales_team",
            "round_off",
            "tax_ids", "charges", "items",
        ]
        read_only_fields = ["id", "order_number"]

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one item is required.")
        for item in value:
            if item.get("quantity", 0) <= 0:
                raise serializers.ValidationError("Item quantity must be greater than zero.")
            if item.get("rate", 0) < 0:
                raise serializers.ValidationError("Item rate cannot be negative.")
        return value

    def _save_items(self, order, items_data):
        order.items.all().delete()
        for item_data in items_data:
            item_data.pop("sales_order", None)
            SalesOrderItem.objects.create(sales_order=order, **item_data)

    def _save_charges(self, order, charges_data):
        order.charges.all().delete()
        for ch in charges_data:
            ch.pop("amount", None)
            SalesOrderCharge.objects.create(sales_order=order, **ch)

    def create(self, validated_data):
        request      = self.context.get("request")
        company      = getattr(request, "company", None)
        items_data   = validated_data.pop("items", [])
        charges_data = validated_data.pop("charges", [])
        taxes        = validated_data.pop("taxes", [])

        order = SalesOrder.objects.create(**validated_data, company=company)
        self._save_items(order, items_data)
        self._save_charges(order, charges_data)
        if taxes:
            order.taxes.set(taxes)
        order.recompute_total()
        return order

    def update(self, instance, validated_data):
        if instance.status not in ("draft",):
            raise serializers.ValidationError(
                "Only draft orders can be edited. Use status transition actions instead."
            )
        items_data   = validated_data.pop("items", None)
        charges_data = validated_data.pop("charges", None)
        taxes        = validated_data.pop("taxes", None)

        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()

        if items_data is not None:
            self._save_items(instance, items_data)
        if charges_data is not None:
            self._save_charges(instance, charges_data)
        if taxes is not None:
            instance.taxes.set(taxes)
        instance.recompute_total()
        return instance


# ─────────────────────────────────────────────────────────────
# Approval / Rejection action serializers
# ─────────────────────────────────────────────────────────────
class ApproveOrderSerializer(serializers.Serializer):
    approval_remarks = serializers.CharField(required=False, allow_blank=True, default="")


class RejectOrderSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(required=True)


# ─────────────────────────────────────────────────────────────
# Proforma Invoice Item
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceItemSerializer(serializers.ModelSerializer):
    item_name         = serializers.CharField(source="item.name", read_only=True)
    item_code         = serializers.CharField(source="item.product_code", read_only=True)
    uom_code          = serializers.CharField(source="uom.code", read_only=True)
    item_variant_name = serializers.CharField(source="item_variant.variant_name", read_only=True)
    item_variant_code = serializers.CharField(source="item_variant.variant_code", read_only=True)

    class Meta:
        model  = ProformaInvoiceItem
        fields = [
            "id",
            "item", "item_name", "item_code",
            "item_variant", "item_variant_name", "item_variant_code",
            "quantity",
            "uom", "uom_code",
            "rate", "amount",
            "remarks",
        ]
        read_only_fields = ["amount"]


# ─────────────────────────────────────────────────────────────
# Proforma Invoice Charge
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceChargeSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ProformaInvoiceCharge
        fields = ["id", "name", "charge_type", "calculation_type", "rate", "amount"]
        read_only_fields = ["amount"]


# ─────────────────────────────────────────────────────────────
# Proforma Invoice (read)
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceSerializer(serializers.ModelSerializer):
    items                          = ProformaInvoiceItemSerializer(many=True, read_only=True)
    charges                        = ProformaInvoiceChargeSerializer(many=True, read_only=True)
    tax_ids                        = serializers.PrimaryKeyRelatedField(source="taxes", many=True, read_only=True)
    tax_details                    = serializers.SerializerMethodField()
    customer_name                  = serializers.CharField(source="customer.name", read_only=True)
    customer_code                  = serializers.CharField(source="customer.customer_code", read_only=True)
    status_display                 = serializers.CharField(source="get_status_display", read_only=True)
    customer_approval_status_display = serializers.CharField(
        source="get_customer_approval_status_display", read_only=True
    )
    sales_order_number             = serializers.CharField(
        source="sales_order.order_number", read_only=True
    )
    created_by_name                = serializers.SerializerMethodField()

    class Meta:
        model  = ProformaInvoice
        fields = [
            "id", "pi_number",
            "sales_order", "sales_order_number",
            "customer", "customer_name", "customer_code",
            "pi_date", "valid_until",
            "status", "status_display",
            "customer_approval_status", "customer_approval_status_display",
            "customer_approval_notes", "customer_approved_at",
            "tax_ids", "tax_details",
            "total_amount", "tax_total", "charges_total", "round_off", "grand_total",
            "remarks_customer", "remarks_internal",
            "created_by", "created_by_name", "created_at", "updated_at",
            "items", "charges",
        ]
        read_only_fields = [
            "pi_number",
            "total_amount", "tax_total", "charges_total", "grand_total",
            "customer_approved_at",
        ]

    def get_tax_details(self, obj):
        return [
            {"id": t.id, "name": t.name, "tax_type": t.tax_type, "rate": str(t.rate)}
            for t in obj.taxes.all()
        ]

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


# ─────────────────────────────────────────────────────────────
# Proforma Invoice (write — create + update)
# ─────────────────────────────────────────────────────────────
class ProformaInvoiceWriteSerializer(serializers.ModelSerializer):
    items   = ProformaInvoiceItemSerializer(many=True)
    tax_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Tax.objects.filter(active=True),
        source="taxes", required=False, default=list,
    )
    charges = ProformaInvoiceChargeSerializer(many=True, required=False, default=list)

    class Meta:
        model  = ProformaInvoice
        fields = [
            "id", "pi_number",
            "sales_order", "customer",
            "pi_date", "valid_until",
            "remarks_customer", "remarks_internal",
            "round_off",
            "tax_ids", "charges", "items",
        ]
        read_only_fields = ["id", "pi_number"]

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one item is required.")
        for item in value:
            if item.get("quantity", 0) <= 0:
                raise serializers.ValidationError("Item quantity must be greater than zero.")
            if item.get("rate", 0) < 0:
                raise serializers.ValidationError("Item rate cannot be negative.")
        return value

    def _save_items(self, pi, items_data):
        pi.items.all().delete()
        for item_data in items_data:
            ProformaInvoiceItem.objects.create(proforma_invoice=pi, **item_data)

    def _save_charges(self, pi, charges_data):
        pi.charges.all().delete()
        for ch in charges_data:
            ch.pop("amount", None)
            ProformaInvoiceCharge.objects.create(proforma_invoice=pi, **ch)

    def create(self, validated_data):
        request      = self.context.get("request")
        company      = getattr(request, "company", None)
        items_data   = validated_data.pop("items", [])
        charges_data = validated_data.pop("charges", [])
        taxes        = validated_data.pop("taxes", [])

        pi = ProformaInvoice.objects.create(**validated_data, company=company)
        self._save_items(pi, items_data)
        self._save_charges(pi, charges_data)
        if taxes:
            pi.taxes.set(taxes)
        pi.recompute_total()
        return pi

    def update(self, instance, validated_data):
        if instance.status not in ("draft",):
            raise serializers.ValidationError(
                "Only draft proforma invoices can be edited."
            )
        items_data   = validated_data.pop("items", None)
        charges_data = validated_data.pop("charges", None)
        taxes        = validated_data.pop("taxes", None)

        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()

        if items_data is not None:
            self._save_items(instance, items_data)
        if charges_data is not None:
            self._save_charges(instance, charges_data)
        if taxes is not None:
            instance.taxes.set(taxes)
        instance.recompute_total()
        return instance


# ─────────────────────────────────────────────────────────────
# Customer approval action serializers
# ─────────────────────────────────────────────────────────────
class CustomerApprovalNotesSerializer(serializers.Serializer):
    notes = serializers.CharField(required=False, allow_blank=True, default="")
