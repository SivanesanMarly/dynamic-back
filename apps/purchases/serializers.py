from rest_framework import serializers
from django.db import transaction
from django.db.models import Sum, F
from decimal import ROUND_HALF_UP, Decimal
from apps.companies.serializers import CompanySerializer

from apps.purchases.models import (
    PurchaseOrder,
    PurchaseOrderDeliverySchedule,
    PurchaseOrderItem,
    GoodsReceiptNote,
    GoodsReceiptNoteItem,
    PurchaseInvoice,
    PurchaseInvoiceItem,
    PurchaseInvoiceCharge,
    PurchasePayment,
    PurchaseReturn,
    PurchaseReturnItem,
    DebitNote,
    DebitNoteItem,
    DebitNoteCharge,
)
from apps.purchases.services import (
    get_invoice_outstanding,
    get_supplier_outstanding,
)
from apps.suppliers.models import Supplier, SupplierLedger, SupplierLedgerEntry
from apps.product.models import Product, UnitOfMeasure
from apps.accounting.models import Tax
from apps.product.serializers import ProductImageSerializer, ProductSerializer
from apps.attachments.models import Attachment
from apps.attachments.serializers import AttachmentSerializer
from apps.attachments.utils import base64_to_file
from apps.suppliers.serializers import SupplierContactSerializer

class SupplierMiniSerializer(serializers.ModelSerializer):
    contacts = SupplierContactSerializer(many=True, read_only=True)
    class Meta:
        model = Supplier
        fields = ["id", "name", "contacts"]


class PaymentSupplierSerializer(serializers.ModelSerializer):
    """Slim supplier view for Payment Details print — includes code and billing city."""
    billing_city = serializers.SerializerMethodField()

    class Meta:
        model = Supplier
        fields = ["id", "supplier_code", "name", "email", "bank_name", "billing_city"]

    def get_billing_city(self, obj):
        addr = obj.addresses.filter(address_type="billing", is_default=True).first()
        return addr.city if addr else ""


class InvoiceMinimalForPaymentSerializer(serializers.ModelSerializer):
    """Invoice data needed on a Payment Details slip."""
    company = CompanySerializer(read_only=True)

    class Meta:
        model = PurchaseInvoice
        fields = ["id", "invoice_number", "invoice_date", "grand_total", "company"]

class SupplierFullSerializer(serializers.ModelSerializer):
    address = serializers.SerializerMethodField()
    tax_info = serializers.SerializerMethodField()
    banking_info = serializers.SerializerMethodField()

    class Meta:
        model = Supplier
        fields = [
            "id",
            "name",
            "supplier_code",
            "legal_name",
            "email",
            "phone",
            "website",
            "address",
            "tax_info",
            "banking_info",
            "status",
        ]

    def get_address(self, obj):
        return obj.full_address()

    def get_tax_info(self, obj):
        return obj.tax_info()

    def get_banking_info(self, obj):
        return obj.banking_info()

class ProductMiniSerializer(serializers.ModelSerializer):
    images = ProductImageSerializer(many=True, read_only=True)
    latest_image = serializers.SerializerMethodField()
    class Meta:
        model = Product
        fields = ["id", "name", "product_code", 'tally_ledger_name', "images", "latest_image"]

    def get_latest_image(self, obj):
        latest = obj.images.order_by("-id").first()
        if latest:
            return ProductImageSerializer(latest, context=self.context).data
        return None


class UOMMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitOfMeasure
        fields = ["id", "name"]


class TaxMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tax
        fields = ["id", "name", "rate", "is_compound"]

class DeliveryScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = PurchaseOrderDeliverySchedule
        fields = ["id", "expected_date", "quantity", "remarks"]

class PurchaseOrderItemSerializer(serializers.ModelSerializer):
    product_detail = ProductMiniSerializer(source="product", read_only=True)
    uom_detail = UOMMiniSerializer(source="uom", read_only=True)
    received_quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        read_only=True
    )
    remaining_quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        read_only=True
    )
    delivery_schedules = DeliveryScheduleSerializer(many=True, required=False)
    taxes = serializers.PrimaryKeyRelatedField(
        queryset=Tax.objects.all(), many=True, required=False
    )
    taxes_detail = TaxMiniSerializer(source="taxes", many=True, read_only=True)

    amount = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrderItem
        fields = [
            "id",
            "product",
            "product_detail",
            "quantity",
            "received_quantity",
            "remaining_quantity",
            "uom",
            "uom_detail",
            "rate",
            "delivery_schedules",
            "amount",
            "taxes",
            "taxes_detail",
            "tax_amount",
        ]
        read_only_fields = ["tax_amount"]

    def get_amount(self, obj):
        return float(obj.quantity) * float(obj.rate)

    def validate(self, data):
        schedules = data.get("delivery_schedules", [])
        qty = data.get("quantity", 0)

        total = sum(s["quantity"] for s in schedules)

        if total > qty:
            raise serializers.ValidationError(
                "Scheduled quantity exceeds item quantity"
            )

        return data


class PurchaseOrderSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(read_only=True)
    supplier_detail = SupplierMiniSerializer(source="supplier", read_only=True)
    company = CompanySerializer(read_only=True)
    items = PurchaseOrderItemSerializer(many=True)

    # read-only nested serializer for response
    items_detail = PurchaseOrderItemSerializer(source="items", many=True, read_only=True)

    total_amount = serializers.SerializerMethodField()
    total_tax_amount = serializers.SerializerMethodField()
    grand_total = serializers.SerializerMethodField()

    # ✅ Total ordered and received
    total_ordered = serializers.SerializerMethodField()
    total_received = serializers.SerializerMethodField()
    attachments = AttachmentSerializer(many=True, required=False)
    uploaded_files = serializers.ListField(
        child=serializers.FileField(),
        write_only=True,
        required=False
    )
    # Add write-only fields for addresses
    billing_address = serializers.DictField(write_only=True, required=True)
    shipping_address = serializers.DictField(write_only=True, required=True)

    # Read-only fields for response
    billing_address_detail = serializers.SerializerMethodField()
    shipping_address_detail = serializers.SerializerMethodField()
    approval_remarks = serializers.CharField(read_only=True)
    source_job_work_order_number = serializers.CharField(
        source="source_job_work_order.order_number", read_only=True, default=None
    )

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "order_number",
            "supplier",
            "supplier_detail",
            "company",
            "order_date",
            "expected_delivery",
            "status",
            "remarks",
            "items",
            "items_detail",
            "total_amount",
            "total_tax_amount",
            "grand_total",
            "total_ordered",
            "total_received",
            "attachments",
            "uploaded_files",
            "billing_address",
            "shipping_address",
            "billing_address_detail",
            "shipping_address_detail",
            "approval_remarks",
            "source",
            "source_sales_order",
            "source_proforma_invoice",
            "source_job_work_order",
            "source_job_work_order_number",
        ]
        read_only_fields = [
            "order_date",
            "status",
            "source",
            "source_sales_order",
            "source_proforma_invoice",
            "source_job_work_order",
            "source_job_work_order_number",
        ]

    def validate(self, data):
        items = data.get("items", [])

        seen = set()

        for item in items:
            key = (item["product"], item["uom"])

            if key in seen:
                raise serializers.ValidationError(
                    "Duplicate product with same UOM in items."
                )

            seen.add(key)

        return data

    # Build response for billing address
    def get_billing_address_detail(self, obj):
        return {
            "name": obj.billing_name,
            "address_line1": obj.billing_address_line1,
            "address_line2": obj.billing_address_line2,
            "city": obj.billing_city,
            "state": obj.billing_state,
            "country": obj.billing_country,
            "postal_code": obj.billing_postal_code,
            "gst_no": obj.billing_gst_no,
        }

    # Build response for shipping address
    def get_shipping_address_detail(self, obj):
        return {
            "name": obj.shipping_name,
            "address_line1": obj.shipping_address_line1,
            "address_line2": obj.shipping_address_line2,
            "city": obj.shipping_city,
            "state": obj.shipping_state,
            "country": obj.shipping_country,
            "postal_code": obj.shipping_postal_code,
            "gst_no": obj.shipping_gst_no,
        }

    def get_total_ordered(self, obj):
        if hasattr(obj, "_total_ordered"):
            return obj._total_ordered or Decimal("0.00")
        total = obj.items.aggregate(total=Sum("quantity"))["total"]
        return total or Decimal("0.00")

    def get_total_received(self, obj):
        if hasattr(obj, "_total_received"):
            return obj._total_received or Decimal("0.00")
        total = GoodsReceiptNoteItem.objects.filter(
            grn__purchase_order=obj
        ).aggregate(total=Sum("quantity_received"))["total"]
        return total or Decimal("0.00")

    def get_total_amount(self, obj):
        if hasattr(obj, "_total_amount"):
            return obj._total_amount or Decimal("0.00")
        return obj.items.aggregate(
            total=Sum(F("quantity") * F("rate"))
        )["total"] or Decimal("0.00")

    def get_total_tax_amount(self, obj):
        return obj.items.aggregate(
            total=Sum("tax_amount")
        )["total"] or Decimal("0.00")

    def get_grand_total(self, obj):
        subtotal = self.get_total_amount(obj)
        tax = self.get_total_tax_amount(obj)
        return (subtotal + tax).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @transaction.atomic
    def create(self, validated_data):
        request = self.context.get("request")
        items = validated_data.pop("items", [])
        attachments = validated_data.pop("attachments", [])
        # Extract addresses from validated_data
        billing_address = validated_data.pop("billing_address", None)
        shipping_address = validated_data.pop("shipping_address", None)

        company = getattr(request, "company", None)

        # Copy fields from selected addresses
        if billing_address:
            for key in [
                "name", "address_line1", "address_line2",
                "city", "state", "country", "postal_code", "gst_no"
            ]:
                validated_data[f"billing_{key}"] = billing_address.get(key)

        if shipping_address:
            for key in [
                "name", "address_line1", "address_line2",
                "city", "state", "country", "postal_code", "gst_no"
            ]:
                validated_data[f"shipping_{key}"] = shipping_address.get(key)

        po = PurchaseOrder.objects.create(**validated_data, company=company)

        # ✅ CREATE ITEMS + SCHEDULES
        for item_data in items:
            schedules = item_data.pop("delivery_schedules", [])
            taxes = item_data.pop("taxes", [])

            item = PurchaseOrderItem.objects.create(
                purchase_order=po,
                **item_data
            )

            if taxes:
                item.taxes.set(taxes)
                item.save()

            for schedule in schedules:
                PurchaseOrderDeliverySchedule.objects.create(
                    purchase_order_item=item,
                    **schedule
                )

        if po:
            for file in attachments:
                file_obj = base64_to_file(
                    file.get("url"),
                    file.get("file_name")
                )
                Attachment.objects.create(
                    file=file_obj,
                    file_size=file.get("file_size"),
                    content_object=po,
                    uploaded_by=self.context["request"].user
                )
        # for item in items:
        #     PurchaseOrderItem.objects.create(purchase_order=po, **item)
        return po

    @transaction.atomic
    def update(self, instance, validated_data):
        request = self.context.get("request")
        # 🔒 Allow update only if status is 'draft'
        if instance.status != "draft":
            raise serializers.ValidationError({
                "non_field_errors": "Purchase order can only be updated while in draft status."
            })

        items = validated_data.pop("items", None)
        attachments = validated_data.pop("attachments", [])
        company = getattr(request, "company", None)

        billing_address = serializers.DictField(write_only=True, required=True)
        shipping_address = serializers.DictField(write_only=True, required=True)

        if validated_data.get("billing_address"):
            billing_address = validated_data.pop("billing_address")
            for key in ["name", "address_line1", "address_line2", "city", "state", "country", "postal_code", "gst_no"]:
                setattr(instance, f"billing_{key}", billing_address.get(key))

        if validated_data.get("shipping_address"):
            shipping_address = validated_data.pop("shipping_address")
            for key in ["name", "address_line1", "address_line2", "city", "state", "country", "postal_code", "gst_no"]:
                setattr(instance, f"shipping_{key}", shipping_address.get(key))

        # Update PurchaseOrder fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        if company:
            instance.company = company

        instance.save()

        # Replace items (if provided)
        if items is not None:
            instance.items.all().delete()
            for item in items:
                schedules = item.pop("delivery_schedules", [])
                taxes = item.pop("taxes", [])
                item_obj = PurchaseOrderItem.objects.create(
                    purchase_order=instance,
                    **item
                )
                if taxes:
                    item_obj.taxes.set(taxes)
                    item_obj.save()
                for schedule in schedules:
                    PurchaseOrderDeliverySchedule.objects.create(
                        purchase_order_item=item_obj,
                        **schedule
                    )

        # Base64 attachments
        for file in attachments:
            if file.get('url'):
                file_obj = base64_to_file(
                    file.get("url"),
                    file.get("file_name")
                )
                Attachment.objects.create(
                    file=file_obj,
                    file_name=file.get("file_name"),
                    file_size=file.get("file_size"),
                    content_object=instance,
                    uploaded_by=self.context["request"].user
                )
        return instance


class GoodsReceiptNoteItemSerializer(serializers.ModelSerializer):
    product_detail = ProductSerializer(source="product", read_only=True)
    uom_detail = UOMMiniSerializer(source="uom", read_only=True)

    class Meta:
        model = GoodsReceiptNoteItem
        fields = [
            "id",
            "product",
            "product_detail",
            "quantity_received",
            "net_weight",
            "uom",
            "uom_detail",
            "grn_price",
            "batch_lot",
        ]


class GoodsReceiptNoteSerializer(serializers.ModelSerializer):
    supplier_detail = SupplierMiniSerializer(source="supplier", read_only=True)
    items = GoodsReceiptNoteItemSerializer(many=True)

    purchase_order_detail = PurchaseOrderSerializer(
        source="purchase_order",
        read_only=True
    )

    # ✅ Add totals
    total_items = serializers.SerializerMethodField()
    total_ordered = serializers.SerializerMethodField()
    total_received = serializers.SerializerMethodField()

    # ✅ Approved by name
    approved_by_name = serializers.SerializerMethodField()
    attachments = AttachmentSerializer(many=True, required=False)
    uploaded_files = serializers.ListField(
        child=serializers.FileField(),
        write_only=True,
        required=False
    )
    department_name = serializers.CharField(source="department.name", read_only=True)

    class Meta:
        model = GoodsReceiptNote
        fields = [
            "id",
            "grn_number",
            "supplier",
            "supplier_detail",
            "purchase_order",
            "purchase_order_detail",
            "warehouse",
            "department",
            "department_name",
            "received_date",
            "status",
            "remarks",
            "items",
            "total_items",
            "total_ordered",
            "total_received",
            "approved_by_name",
            "approved_at",
            "supplier_invoice_number",
            "supplier_invoice_date",
            "supplier_invoice_attachment",
            "attachments",
            "uploaded_files",
        ]
        read_only_fields = ["grn_number", "received_date", "status"]

    def validate(self, data):
        purchase_order = data.get("purchase_order")
        items = data.get("items", [])

        if not purchase_order:
            raise serializers.ValidationError("Purchase order is required.")

        # One query: all PO items keyed by product_id
        po_items_by_product = {
            poi.product_id: poi
            for poi in purchase_order.items.select_related("product").all()
        }

        # One query: already-received quantities per product across confirmed GRNs
        received_by_product = dict(
            GoodsReceiptNoteItem.objects.filter(
                grn__purchase_order=purchase_order,
                grn__status__in=("received", "approved", "invoiced"),
            )
            .values("product_id")
            .annotate(received=Sum("quantity_received"))
            .values_list("product_id", "received")
        )

        for item_data in items:
            product = item_data.get("product")
            product_id = product.id if hasattr(product, "id") else int(product)
            quantity_received = item_data.get("quantity_received")

            po_item = po_items_by_product.get(product_id)
            if not po_item:
                raise serializers.ValidationError(
                    f"Product {product_id} not found in purchase order."
                )

            already_received = Decimal(str(received_by_product.get(product_id, 0)))
            remaining = po_item.quantity - already_received

            if quantity_received > remaining:
                raise serializers.ValidationError(
                    f"Cannot receive {quantity_received} units of {po_item.product.name}. "
                    f"Only {remaining} remaining."
                )

            if quantity_received <= 0:
                raise serializers.ValidationError(
                    f"Received quantity must be greater than 0 for {po_item.product.name}."
                )

        return data

    def get_total_items(self, obj):
        if hasattr(obj, "_total_items"):
            return obj._total_items or 0
        return obj.items.count()

    def get_total_ordered(self, obj):
        if hasattr(obj, "_total_ordered"):
            return obj._total_ordered or Decimal("0.00")
        if not obj.purchase_order:
            return Decimal("0.00")
        total = obj.purchase_order.items.aggregate(total=Sum("quantity"))["total"]
        return total or Decimal("0.00")

    def get_total_received(self, obj):
        if hasattr(obj, "_total_received"):
            return obj._total_received or Decimal("0.00")
        total = obj.items.aggregate(total=Sum("quantity_received"))["total"]
        return total or Decimal("0.00")

    def get_approved_by_name(self, obj):
        if obj.approved_by:
            # Use full name if available, else fallback to username
            return obj.approved_by.get_full_name() or obj.approved_by.username
        return None

    @transaction.atomic
    def create(self, validated_data):
        request = self.context.get("request")
        items = validated_data.pop("items", [])
        attachments = validated_data.pop("attachments", [])
        created_by = validated_data.pop("created_by", request.user if request else None)
        company = getattr(request, "company", None)
        grn = GoodsReceiptNote.objects.create(
            **validated_data,
            company=company,
            created_by=created_by,
        )

        if grn:
            for file in attachments:
                if file.get("url"):
                    file_obj = base64_to_file(
                        file.get("url"),
                        file.get("file_name")
                    )
                    Attachment.objects.create(
                        file=file_obj,
                        file_size=file.get("file_size"),
                        content_object=grn,
                        uploaded_by=self.context["request"].user
                    )

        GoodsReceiptNoteItem.objects.bulk_create([
            GoodsReceiptNoteItem(grn=grn, **item) for item in items
        ])
        return grn


class PurchaseInvoiceItemSerializer(serializers.ModelSerializer):
    product_detail = ProductMiniSerializer(source="product", read_only=True)
    uom_detail = UOMMiniSerializer(source="uom", read_only=True)
    taxes_detail = TaxMiniSerializer(source="taxes", many=True, read_only=True)

    taxes = serializers.PrimaryKeyRelatedField(
        queryset=Tax.objects.all(), many=True, required=False
    )

    class Meta:
        model = PurchaseInvoiceItem
        fields = [
            "id",
            "product",
            "product_detail",
            "quantity",
            "uom",
            "uom_detail",
            "rate",
            "amount",
            "taxes",
            "taxes_detail",
            "tax_amount",
        ]
        read_only_fields = ["amount", "tax_amount"]

    def validate(self, attrs):
        invoice = self.context.get("invoice")
        if invoice and invoice.grn:
            grn_item = invoice.grn.items.filter(
                product=attrs["product"],
                uom=attrs["uom"],
            ).first()

            if not grn_item:
                raise serializers.ValidationError("Item not found in GRN")

            if attrs["quantity"] > grn_item.remaining_invoice_quantity:
                raise serializers.ValidationError(
                    f"Quantity exceeds GRN balance "
                    f"({grn_item.remaining_invoice_quantity})"
                )
        return attrs


class PurchaseInvoiceChargeSerializer(serializers.ModelSerializer):
    taxes_detail = TaxMiniSerializer(source="taxes", many=True, read_only=True)
    taxes = serializers.PrimaryKeyRelatedField(
        queryset=Tax.objects.all(), many=True, required=False
    )
    calculation_type = serializers.ChoiceField(
        choices=PurchaseInvoiceCharge.CALCULATION_TYPE,
        default='fixed'
    )

    class Meta:
        model = PurchaseInvoiceCharge
        fields = [
            "id",
            "name",
            "charge_type",
            "calculation_type",
            "rate",
            "amount",
            "tax_amount",
            "total_amount",
            "taxable",
            "taxes",
            "taxes_detail",
        ]
        read_only_fields = ["amount", "tax_amount", "total_amount"]


class PurchaseInvoiceSerializer(serializers.ModelSerializer):
    invoice_date = serializers.SerializerMethodField()
    supplier = serializers.PrimaryKeyRelatedField(
        queryset=Supplier.objects.all(),
        required=True
    )
    supplier_detail = SupplierFullSerializer(source="supplier", read_only=True)
    company = CompanySerializer(read_only=True)
    grn_detail = serializers.SerializerMethodField()
    items = PurchaseInvoiceItemSerializer(many=True)
    charges = PurchaseInvoiceChargeSerializer(many=True, required=False)
    outstanding_amount = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()  # <-- Add this
    pending_amount = serializers.SerializerMethodField()  # <-- Add this
    # purchase_order_detail = serializers.SerializerMethodField()  # <-- new field
    purchase_order_detail = PurchaseOrderSerializer(source="purchase_order", read_only=True)  # <-- new field

    # Tax breakdown for frontend
    tax_breakdown_detail = serializers.SerializerMethodField()

    # ✅ Add GRNs as a writable field
    grns = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=True,
        help_text="List of GRN IDs linked to this invoice"
    )

    payment_approved_by_name = serializers.SerializerMethodField()
    payment_approval_status = serializers.CharField(read_only=True)
    payment_approved_at = serializers.DateTimeField(read_only=True)
    payment_approval_remarks = serializers.CharField(read_only=True)
    reapproval_remarks = serializers.CharField(read_only=True)
    reapproved_by_name = serializers.SerializerMethodField()
    reapproved_at = serializers.DateTimeField(read_only=True)

    # payment_status = serializers.CharField(read_only=True)  # display only

    # payment_status = serializers.SerializerMethodField()

    verified_remarks = serializers.CharField(read_only=True)  # display only

    attachments = AttachmentSerializer(many=True, required=False)
    uploaded_files = serializers.ListField(
        child=serializers.FileField(),
        write_only=True,
        required=False
    )
    round_off = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    def to_internal_value(self, data):
        if data.get("supplier") == 0:
            raise serializers.ValidationError({
                "supplier": "Please select a valid supplier."
            })
        return super().to_internal_value(data)

    class Meta:
        model = PurchaseInvoice
        fields = [
            "id",
            "invoice_number",
            "invoice_date",
            "supplier",
            "supplier_detail",
            "grn",
            "grn_detail",
            "purchase_order",
            "purchase_order_detail",
            "supplier_invoice_number",
            "supplier_invoice_date",
            "supplier_invoice_amount",
            "total_amount",
            "tax_amount",
            "charges_total",
            "grand_total",
            "paid_amount",
            "pending_amount",
            "status",
            "remarks",
            "items",
            "charges",
            "outstanding_amount",
            "grns",
            "tax_breakdown_detail",
            "payment_status",
            "payment_approval_status",
            "payment_approved_by_name",
            "payment_approved_at",
            "payment_approval_remarks",
            "reapproval_remarks",
            "reapproved_by_name",
            "reapproved_at",
            "attachments",
            "uploaded_files",
            "round_off",
            "verified_remarks",
            "company",
        ]
        read_only_fields = [
            "invoice_number",
            "total_amount",
            "tax_amount",
            "charges_total",
            "grand_total",
        ]

    def get_invoice_date(self, obj):
        if obj.invoice_date:
            # Convert datetime to date string (safely)
            return obj.invoice_date.strftime("%d-%m-%Y")
        return None

    def validate(self, data):
        errors = {}
        # Supplier validation
        supplier = data.get("supplier")
        if not supplier:
            errors["supplier"] = "Supplier is required."

        # GRN validation
        grns = data.get("grns")
        if not grns:
            errors["grns"] = "At least one GRN must be selected."
        else:
            grn_qs = GoodsReceiptNote.objects.filter(id__in=grns)
            if grn_qs.count() != len(grns):
                errors["grns"] = "One or more invalid GRN IDs."
            else:
                not_received = grn_qs.exclude(status="approved")
                if not_received.exists():
                    bad = ", ".join(not_received.values_list("grn_number", flat=True))
                    errors["grns"] = f"GRN(s) not in approved status: {bad}. Please approve the GRN before creating an invoice."
                else:
                    already_invoiced = grn_qs.filter(
                        invoices__status__in=["draft", "verified", "approved"]
                    ).distinct()
                    if already_invoiced.exists():
                        bad = ", ".join(already_invoiced.values_list("grn_number", flat=True))
                        errors["grns"] = f"Invoice already exists for GRN(s): {bad}."

        # Items validation
        items = data.get("items")
        if not items:
            errors["items"] = "At least one item is required."

        # Invoice date validation
        supplier_invoice_date = data.get("supplier_invoice_date")
        if not supplier_invoice_date:
            errors["supplier_invoice_date"] = "Supplier Invoice date is required."

        supplier_invoice_number = data.get("supplier_invoice_number")
        if not supplier_invoice_number:
            errors["supplier_invoice_number"] = "Supplier Invoice Number is required."

        supplier_invoice_amount = data.get("supplier_invoice_amount")
        if not supplier_invoice_amount:
            errors["supplier_invoice_amount"] = "Supplier Invoice Amount is required."

        purchase_order = data.get("purchase_order")
        if not purchase_order:
            errors["purchase_order"] = "Please select purchase order"

        if errors:
            raise serializers.ValidationError(errors)

        return data

    def get_paid_amount(self, obj):
        return obj.paid_amount

    def get_pending_amount(self, obj):
        return obj.grand_total - obj.paid_amount

    def get_payment_approved_by_name(self, obj):
        if obj.payment_approved_by:
            return obj.payment_approved_by.get_full_name() or obj.payment_approved_by.username
        return None

    def get_reapproved_by_name(self, obj):
        if obj.reapproved_by:
            return obj.reapproved_by.get_full_name() or obj.reapproved_by.username
        return None

    def get_grn_detail(self, obj):
        if not obj.grn:
            return None
        return {
            "id": obj.grn.id,
            "grn_number": obj.grn.grn_number,
            "received_date": obj.grn.received_date,
        }

    def get_purchase_order_detail(self, obj):
        """
        Returns basic purchase order info for the invoice.
        """
        if not obj.purchase_order:
            return None
        po = obj.purchase_order
        return {
            "id": po.id,
            "order_number": po.order_number,
            "supplier_id": po.supplier.id if po.supplier else None,
            "supplier_name": po.supplier.name if po.supplier else None,
            "order_date": po.order_date,
            "status": po.status,
        }

    def get_outstanding_amount(self, obj):
        return get_invoice_outstanding(obj)

    def get_tax_breakdown_detail(self, obj):
        """
        Returns per-tax totals aggregated across:
          - all item taxes
          - taxable charge taxes only (charges with taxable=True)
        Non-taxable charges (e.g. discounts with taxable=False) are excluded.
        """
        tax_totals: dict[int, dict] = {}  # tax_id -> {"name", "rate", "amount"}

        # Process items
        for item in obj.items.all():
            base_amount = item.amount
            for tax in item.taxes.all():
                if tax.id not in tax_totals:
                    tax_totals[tax.id] = {
                        "id": tax.id,
                        "name": tax.name,
                        "rate": tax.rate,
                        "amount": Decimal("0.00"),
                    }
                if tax.is_compound:
                    tax_totals[tax.id]["amount"] += (base_amount + tax_totals[tax.id]["amount"]) * (tax.rate / Decimal("100"))
                else:
                    tax_totals[tax.id]["amount"] += base_amount * (tax.rate / Decimal("100"))

        # Process charges — only include tax when charge.taxable is True.
        # Addition charges add to the tax total; deduction charges subtract.
        for charge in obj.charges.all():
            if not charge.taxable:
                continue
            base_amount = charge.amount
            sign = Decimal("1") if charge.charge_type == "addition" else Decimal("-1")
            for tax in charge.taxes.all():
                if tax.id not in tax_totals:
                    tax_totals[tax.id] = {
                        "id": tax.id,
                        "name": tax.name,
                        "rate": tax.rate,
                        "amount": Decimal("0.00"),
                    }
                if tax.is_compound:
                    tax_totals[tax.id]["amount"] += sign * (base_amount + abs(tax_totals[tax.id]["amount"])) * (tax.rate / Decimal("100"))
                else:
                    tax_totals[tax.id]["amount"] += sign * base_amount * (tax.rate / Decimal("100"))

        return [
            {
                "id": t["id"],
                "name": t["name"],
                "rate": float(t["rate"]),
                "amount": float(t["amount"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            }
            for t in tax_totals.values()
        ]

    # ----------------------------
    # CREATE (MAIN FIX AREA)
    # ----------------------------
    @transaction.atomic
    def create(self, validated_data):
        request = self.context.get("request")
        items_data = validated_data.pop("items")
        charges_data = validated_data.pop("charges", [])
        attachments = validated_data.pop("attachments", [])
        uploaded_files = validated_data.pop("uploaded_files", [])
        grns = validated_data.pop("grns")
        company = getattr(request, "company", None)

        created_by = validated_data.pop("created_by", request.user if request else None)

        # Lock GRN rows for the duration of the transaction to prevent
        # two concurrent requests from invoicing the same GRN simultaneously.
        grn_qs = GoodsReceiptNote.objects.select_for_update().filter(id__in=grns)
        if grn_qs.count() != len(grns):
            raise serializers.ValidationError({"grns": "Invalid GRNs"})

        not_received = grn_qs.exclude(status="approved")
        if not_received.exists():
            raise serializers.ValidationError({
                "grns": "One or more GRNs are not in approved status. Please approve the GRN before creating an invoice."
            })

        already_invoiced = grn_qs.filter(
            invoices__status__in=["draft", "verified", "approved"]
        ).distinct()
        if already_invoiced.exists():
            grn_numbers = ", ".join(already_invoiced.values_list("grn_number", flat=True))
            raise serializers.ValidationError({
                "grns": f"Invoice already exists for GRN(s): {grn_numbers}."
            })

        # ✅ Set Purchase Order from GRN
        first_grn = grn_qs.first()
        validated_data["purchase_order"] = first_grn.purchase_order
        validated_data["grn"] = first_grn

        # ✅ Create Invoice
        invoice = PurchaseInvoice.objects.create(
            **validated_data,
            company=company,
            created_by=created_by,
        )

        # ----------------------------
        # CREATE ITEMS
        # ----------------------------
        for item_data in items_data:
            taxes = item_data.pop("taxes", [])

            item = PurchaseInvoiceItem.objects.create(
                purchase_invoice=invoice,
                **item_data
            )
            item.taxes.set(taxes)

            # Calculate item tax ONLY
            running_amount = item.amount
            item_tax = Decimal("0.00")

            for tax in item.taxes.all():
                tax_amt = running_amount * (tax.rate / Decimal("100"))
                item_tax += tax_amt

                if tax.is_compound:
                    running_amount += tax_amt

            item.tax_amount = item_tax
            item.save(update_fields=["tax_amount"])

        # ----------------------------
        # CREATE CHARGES (NO CALC HERE)
        # ----------------------------
        for charge_data in charges_data:
            taxes = charge_data.pop("taxes", [])

            charge = PurchaseInvoiceCharge.objects.create(
                purchase_invoice=invoice,
                **charge_data
            )
            charge.taxes.set(taxes)

        # ----------------------------
        # ✅ FINAL STEP (MOST IMPORTANT)
        # ----------------------------
        invoice.recalc_totals()
        invoice.update_supplier_ledger()

        # ----------------------------
        # UPDATE GRNs
        # ----------------------------
        grn_qs.update(status="invoiced")

        return invoice

    @transaction.atomic
    def update(self, instance, validated_data):
        """
        Update invoice header fields, replace items and charges,
        then recalc_totals so tax_amount / grand_total / tax_breakdown_detail
        always reflect the latest taxable flags and amounts.
        """
        if instance.status not in ("draft",):
            raise serializers.ValidationError(
                {"non_field_errors": "Only draft invoices can be edited."}
            )

        items_data   = validated_data.pop("items",   None)
        charges_data = validated_data.pop("charges", None)
        validated_data.pop("grns", None)
        validated_data.pop("uploaded_files", None)
        validated_data.pop("attachments", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                taxes = item_data.pop("taxes", [])
                item = PurchaseInvoiceItem.objects.create(
                    purchase_invoice=instance,
                    **item_data
                )
                item.taxes.set(taxes)

        if charges_data is not None:
            instance.charges.all().delete()
            for charge_data in charges_data:
                taxes = charge_data.pop("taxes", [])
                charge = PurchaseInvoiceCharge.objects.create(
                    purchase_invoice=instance,
                    **charge_data
                )
                charge.taxes.set(taxes)

        # Always recalculate so tax_breakdown_detail reflects current taxable flags
        instance.recalc_totals()
        instance.update_supplier_ledger()

        return instance


class DebitNoteMinimalSerializer(serializers.ModelSerializer):
    available_amount = serializers.SerializerMethodField()

    class Meta:
        model = DebitNote
        fields = ["id", "debit_note_number", "date", "grand_total", "available_amount"]

    def get_available_amount(self, obj):
        return obj.available_amount


class PurchasePaymentSerializer(serializers.ModelSerializer):
    supplier_detail = PaymentSupplierSerializer(source="supplier", read_only=True)
    invoice_detail = InvoiceMinimalForPaymentSerializer(source="invoice", read_only=True)
    invoice = serializers.PrimaryKeyRelatedField(
        queryset=PurchaseInvoice.objects.all(),
        required=False,
        allow_null=True
    )
    debit_note = serializers.PrimaryKeyRelatedField(
        queryset=DebitNote.objects.all(),
        required=False,
        allow_null=True
    )
    debit_note_number = serializers.CharField(source="debit_note.debit_note_number", read_only=True)
    attachments = AttachmentSerializer(many=True, read_only=True)
    uploaded_files = serializers.ListField(
        child=serializers.FileField(),
        write_only=True,
        required=False
    )
    class Meta:
        model = PurchasePayment
        fields = [
            "id",
            "supplier",
            "supplier_detail",
            "invoice",
            "invoice_detail",
            "debit_note",
            "debit_note_number",
            "payment_date",
            "payment_mode",
            "amount",
            "tds_amount",
            "reference_number",
            "remarks",
            "attachments",
            "uploaded_files",
        ]

    def validate(self, attrs):
        supplier = attrs.get("supplier")
        invoice = attrs.get("invoice")
        amount = Decimal(attrs.get("amount"))
        tds_amount = Decimal(attrs.get("tds_amount", 0))
        payment_mode = attrs.get("payment_mode")
        debit_note = attrs.get("debit_note")
        total_settlement = amount + tds_amount

        if amount <= 0:
            raise serializers.ValidationError({
                "amount": "Payment amount must be greater than zero"
            })
        if tds_amount < 0:
            raise serializers.ValidationError({
                "tds_amount": "TDS amount cannot be negative"
            })

        if payment_mode == "debit_note":
            if not debit_note:
                raise serializers.ValidationError({
                    "debit_note": "A debit note is required for debit_note payment mode."
                })
            if debit_note.status != "approved":
                raise serializers.ValidationError({
                    "debit_note": "Debit note must be approved."
                })
            if debit_note.supplier_id != supplier.id:
                raise serializers.ValidationError({
                    "debit_note": "Debit note supplier does not match payment supplier."
                })
            available = debit_note.available_amount
            if amount > available:
                raise serializers.ValidationError({
                    "amount": f"Amount exceeds debit note available balance ({available})."
                })
            if invoice is not None and total_settlement > invoice.outstanding_amount:
                raise serializers.ValidationError({
                    "amount": f"Amount exceeds invoice outstanding ({invoice.outstanding_amount})."
                })
        elif invoice is not None:
            outstanding = invoice.outstanding_amount
            if total_settlement > outstanding:
                raise serializers.ValidationError({
                    "amount": f"Payment (cash + TDS ₹{total_settlement}) exceeds invoice outstanding ({outstanding})"
                })
        else:
            supplier_outstanding = get_supplier_outstanding(supplier)
            if total_settlement > supplier_outstanding:
                raise serializers.ValidationError({
                    "amount": f"Payment (cash + TDS ₹{total_settlement}) exceeds supplier outstanding balance ({supplier_outstanding})"
                })

        return attrs

    def create(self, validated_data):
        """
        Create PurchasePayment safely and handle SupplierLedgerEntry.
        """
        uploaded_files = validated_data.pop("uploaded_files", [])
        # Ensure amount is Decimal
        validated_data['amount'] = Decimal(validated_data['amount'])

        # Create PurchasePayment instance
        # Note: PurchasePayment.save() automatically creates the SupplierLedgerEntry on creation
        payment = PurchasePayment.objects.create(**validated_data)

        if payment:
            for file in uploaded_files:
                Attachment.objects.create(
                    file=file,
                    content_object=payment,
                    uploaded_by=self.context["request"].user
                )

        return payment

class SupplierLedgerSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierLedgerEntry
        fields = [
            "id",
            "entry_date",
            "debit_amount",
            "credit_amount",
            "reference_number",
            "description",
        ]

# --------------------------
# Purchase Return Serializers
# --------------------------
class PurchaseReturnItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    uom_name = serializers.CharField(source="uom.name", read_only=True)
    grn_item_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = PurchaseReturnItem
        fields = [
            "id", "product", "product_name", "grn_item_id",
            "quantity", "uom", "uom_name", "rate", "amount",
        ]


class PurchaseReturnSerializer(serializers.ModelSerializer):
    items = PurchaseReturnItemSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    grn_number = serializers.CharField(source="grn.grn_number", read_only=True)
    invoice_number = serializers.CharField(source="invoice.invoice_number", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    confirmed_by_name = serializers.CharField(source="confirmed_by.get_full_name", read_only=True)

    class Meta:
        model = PurchaseReturn
        fields = [
            "id", "return_number", "supplier", "supplier_name",
            "grn", "grn_number", "invoice", "invoice_number",
            "warehouse", "warehouse_name",
            "return_date", "reason", "status", "remarks",
            "total_amount", "items",
            "confirmed_by_name", "confirmed_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "return_number", "status", "total_amount",
            "confirmed_by_name", "confirmed_at",
        ]

    def validate(self, data):
        items = data.get("items", [])
        if not items:
            raise serializers.ValidationError("At least one item is required.")
        return data

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop("items")
        purchase_return = PurchaseReturn.objects.create(**validated_data)
        for item_data in items_data:
            item_data.pop("grn_item_id", None)
            PurchaseReturnItem.objects.create(purchase_return=purchase_return, **item_data)
        return purchase_return

    @transaction.atomic
    def update(self, instance, validated_data):
        if instance.status != "draft":
            raise serializers.ValidationError("Only draft returns can be edited.")
        items_data = validated_data.pop("items", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                item_data.pop("grn_item_id", None)
                PurchaseReturnItem.objects.create(purchase_return=instance, **item_data)
        return instance


# --------------------------
# Debit Note Serializers
# --------------------------
class DebitNoteChargeSerializer(serializers.ModelSerializer):
    taxes = serializers.PrimaryKeyRelatedField(
        queryset=Tax.objects.all(), many=True, required=False
    )

    class Meta:
        model = DebitNoteCharge
        fields = [
            "id", "name", "charge_type", "calculation_type",
            "rate", "amount", "taxable", "taxes", "tax_amount", "total_amount",
        ]
        read_only_fields = ["amount", "tax_amount", "total_amount"]


class DebitNoteItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    uom_name = serializers.CharField(source="uom.name", read_only=True)
    taxes = serializers.PrimaryKeyRelatedField(
        queryset=Tax.objects.all(), many=True, required=False
    )
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    quantity = serializers.DecimalField(max_digits=15, decimal_places=3, required=False, default=1)

    class Meta:
        model = DebitNoteItem
        fields = [
            "id", "product", "product_name", "description",
            "quantity", "uom", "uom_name", "rate", "amount",
            "taxes", "tax_amount",
        ]
        read_only_fields = ["amount", "tax_amount"]


class DebitNoteSerializer(serializers.ModelSerializer):
    items = DebitNoteItemSerializer(many=True)
    charges = DebitNoteChargeSerializer(many=True, required=False, default=list)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    purchase_return_number = serializers.CharField(
        source="purchase_return.return_number", read_only=True
    )
    invoice_number = serializers.CharField(source="invoice.invoice_number", read_only=True)
    approved_by_name = serializers.CharField(source="approved_by.get_full_name", read_only=True)

    class Meta:
        model = DebitNote
        fields = [
            "id", "debit_note_number", "supplier", "supplier_name",
            "purchase_return", "purchase_return_number",
            "invoice", "invoice_number",
            "date", "reason", "status", "remarks",
            "debit_note_type",
            "total_amount", "tax_amount", "charges_total", "grand_total",
            "items", "charges",
            "approved_by_name", "approved_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "debit_note_number", "status",
            "total_amount", "tax_amount", "charges_total", "grand_total",
            "approved_by_name", "approved_at",
        ]

    def validate(self, data):
        if not data.get("items"):
            raise serializers.ValidationError("At least one item is required.")
        return data

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop("items")
        charges_data = validated_data.pop("charges", [])
        debit_note = DebitNote.objects.create(**validated_data)
        for item_data in items_data:
            taxes = item_data.pop("taxes", [])
            item = DebitNoteItem.objects.create(debit_note=debit_note, **item_data)
            if taxes:
                item.taxes.set(taxes)
                item.save()
        for charge_data in charges_data:
            taxes = charge_data.pop("taxes", [])
            charge = DebitNoteCharge.objects.create(debit_note=debit_note, **charge_data)
            if taxes:
                charge.taxes.set(taxes)
        debit_note.recalc_totals()
        return debit_note

    @transaction.atomic
    def update(self, instance, validated_data):
        if instance.status != "draft":
            raise serializers.ValidationError("Only draft debit notes can be edited.")
        items_data = validated_data.pop("items", None)
        charges_data = validated_data.pop("charges", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                taxes = item_data.pop("taxes", [])
                item = DebitNoteItem.objects.create(debit_note=instance, **item_data)
                if taxes:
                    item.taxes.set(taxes)
                    item.save()
        if charges_data is not None:
            instance.charges.all().delete()
            for charge_data in charges_data:
                taxes = charge_data.pop("taxes", [])
                charge = DebitNoteCharge.objects.create(debit_note=instance, **charge_data)
                if taxes:
                    charge.taxes.set(taxes)
        instance.recalc_totals()
        return instance


class GRNToInvoiceSerializer(serializers.Serializer):
    grn_id = serializers.IntegerField()
    invoice_date = serializers.DateField()

    def validate_grn_id(self, value):
        grn = GoodsReceiptNote.objects.filter(id=value).first()
        if not grn:
            raise serializers.ValidationError("Invalid GRN")
        if grn.status != "approved":
            raise serializers.ValidationError("GRN must be in approved status before creating an invoice.")
        if grn.is_fully_invoiced:
            raise serializers.ValidationError("GRN already fully invoiced")
        self.context["grn"] = grn
        return value

    @transaction.atomic
    def create(self, validated_data):
        from services import create_invoice_from_grn

        return create_invoice_from_grn(
            grn=self.context["grn"],
            invoice_date=validated_data["invoice_date"],
            user=self.context["request"].user,
        )
