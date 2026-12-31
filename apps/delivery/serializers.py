from django.db import transaction
from rest_framework import serializers
from .models import (
    PackingBox, PackingBoxItem,
    CustomerDeliveryChallan, CustomerDCItem,
    JobWorkChallan, JobWorkItem,
    JobWorkReceipt, JobWorkReceiptItem,
)
from apps.inventory.models import Stock, StockLedgerEntry


# ─── Packing Box ─────────────────────────────────────────────────────────────

class PackingBoxItemSerializer(serializers.ModelSerializer):
    product_name   = serializers.CharField(source="product.name", read_only=True)
    product_code   = serializers.CharField(source="product.product_code", read_only=True)
    uom_code       = serializers.CharField(source="uom.code", read_only=True)
    dispatched_qty = serializers.SerializerMethodField()
    pending_qty    = serializers.SerializerMethodField()
    balance_qty    = serializers.SerializerMethodField()

    class Meta:
        model  = PackingBoxItem
        fields = [
            "id", "packing_box",
            "product", "product_name", "product_code",
            "quantity", "uom", "uom_code", "remarks",
            "dispatched_qty", "pending_qty", "balance_qty",
        ]
        read_only_fields = ["packing_box"]

    def _key(self, obj):
        return (getattr(obj, "packing_box_id", None), obj.product_id, obj.uom_id)

    def get_dispatched_qty(self, obj):
        cache = self.context.get("_dispatched_cache", {})
        return str(cache.get(self._key(obj), 0))

    def get_pending_qty(self, obj):
        cache = self.context.get("_pending_cache", {})
        return str(cache.get(self._key(obj), 0))

    def get_balance_qty(self, obj):
        dispatched = self.context.get("_dispatched_cache", {}).get(self._key(obj), 0)
        pending    = self.context.get("_pending_cache", {}).get(self._key(obj), 0)
        return str(obj.quantity - dispatched - pending)


class PackingBoxSerializer(serializers.ModelSerializer):
    items           = PackingBoxItemSerializer(many=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default=None)
    category_name   = serializers.CharField(source="category.name", read_only=True)
    packed_by_name  = serializers.CharField(source="packed_by.get_full_name", read_only=True)
    item_count      = serializers.SerializerMethodField()
    delivery_status = serializers.SerializerMethodField()

    class Meta:
        model  = PackingBox
        fields = [
            "id", "box_number", "barcode",
            "category", "category_name",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "status", "delivery_status", "remarks",
            "packed_by", "packed_by_name", "packed_at",
            "item_count", "items",
            "created_at", "updated_at",
        ]
        read_only_fields = ["box_number", "barcode", "packed_by", "packed_at"]

    def get_item_count(self, obj):
        return obj.items.count()

    def get_delivery_status(self, obj):
        if obj.status in ("open", "partial_dispatch", "dispatched", "delivered"):
            return obj.status
        # packed — refine using pre-computed CDC caches
        dispatched_cache = self.context.get("_dispatched_cache", {})
        pending_cache    = self.context.get("_pending_cache", {})
        total_packed = total_dispatched = total_pending = 0
        for item in obj.items.all():
            key = (obj.pk, item.product_id, item.uom_id)
            total_packed     += float(item.quantity)
            total_dispatched += float(dispatched_cache.get(key, 0))
            total_pending    += float(pending_cache.get(key, 0))
        total_balance = total_packed - total_dispatched - total_pending
        if total_packed > 0 and total_balance <= 0:
            return "fully_dispatched"
        if total_dispatched > 0:
            return "part_delivered"
        if total_pending > 0:
            return "pending_dc"
        return "packed"

    def to_representation(self, instance):
        from django.db.models import Sum

        def _build_cache(statuses):
            rows = (
                CustomerDCItem.objects
                .filter(packing_box=instance, challan__status__in=statuses)
                .values("product_id", "uom_id")
                .annotate(total=Sum("dc_quantity"))
            )
            return {(instance.pk, r["product_id"], r["uom_id"]): r["total"] for r in rows}

        # Stock actually deducted (dispatch action ran)
        self.context["_dispatched_cache"] = _build_cache(["dispatched", "delivered"])
        # Reserved in draft/confirmed CDCs — not yet shipped
        self.context["_pending_cache"]    = _build_cache(["draft", "confirmed"])
        return super().to_representation(instance)

    def create(self, validated_data):
        items_data = validated_data.pop("items", [])
        # Auto-derive category_id from the first item's product when not supplied.
        # Only set category_id (not the instance) so Django's __init__ has a single
        # unambiguous value; _generate_number() fetches the category via all_objects.
        if not validated_data.get("category") and items_data:
            first_product = items_data[0].get("product")
            cat_id = getattr(first_product, "category_id", None)
            if cat_id:
                validated_data.pop("category", None)   # remove any None from DRF
                validated_data["category_id"] = cat_id
        box = PackingBox.objects.create(**validated_data)
        for item in items_data:
            PackingBoxItem.objects.create(packing_box=box, **item)
        return box

    def update(self, instance, validated_data):
        items_data = validated_data.pop("items", None)
        # Re-derive category_id from first item when items are replaced and no override
        if items_data is not None and not validated_data.get("category"):
            first_product = items_data[0].get("product") if items_data else None
            cat_id = getattr(first_product, "category_id", None)
            if cat_id:
                validated_data.pop("category", None)
                validated_data["category_id"] = cat_id
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item in items_data:
                PackingBoxItem.objects.create(packing_box=instance, **item)
        return instance


class PackingBoxMinimalSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    item_count     = serializers.SerializerMethodField()

    class Meta:
        model  = PackingBox
        fields = ["id", "box_number", "barcode", "status", "warehouse", "warehouse_name", "item_count"]

    def get_item_count(self, obj):
        return obj.items.count()


# ─── Customer Delivery Challan ────────────────────────────────────────────────

class CustomerDCItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_code     = serializers.CharField(source="uom.code", read_only=True)
    box_number   = serializers.CharField(source="packing_box.box_number", read_only=True)

    class Meta:
        model  = CustomerDCItem
        fields = [
            "id", "challan",
            "packing_box", "box_number",
            "product", "product_name", "product_code",
            "uom", "uom_code",
            "packed_quantity", "dc_quantity",
            "remarks",
            "num_boxes", "customer_product_code", "customer_po_number",
        ]
        read_only_fields = ["challan"]


class CustomerDeliveryChallanSerializer(serializers.ModelSerializer):
    items                   = CustomerDCItemSerializer(many=True, read_only=True)
    warehouse_name          = serializers.CharField(source="warehouse.name", read_only=True)
    department_name         = serializers.CharField(source="department.name", read_only=True)
    customer_code           = serializers.CharField(source="customer.customer_code", read_only=True)
    delivery_address_detail = serializers.SerializerMethodField()
    sales_invoice_number    = serializers.CharField(source="sales_invoice.invoice_number", read_only=True)
    sales_invoice_date      = serializers.DateField(source="sales_invoice.invoice_date", read_only=True)
    invoice_status          = serializers.CharField(read_only=True)
    created_by_name         = serializers.SerializerMethodField()
    dispatched_by_name      = serializers.SerializerMethodField()

    class Meta:
        model  = CustomerDeliveryChallan
        fields = [
            "id", "dc_number", "dc_date",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "customer", "customer_code", "customer_name",
            "delivery_address", "delivery_address_detail", "delivery_address_text",
            "status", "dispatch_type",
            "transport_name", "lr_number", "driver_name", "mbl_number",
            "remarks",
            "sales_invoice", "sales_invoice_number", "sales_invoice_date", "invoice_status",
            "created_by", "created_by_name",
            "dispatched_by", "dispatched_by_name", "dispatched_at", "delivered_at",
            "items",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "dc_number", "customer_name", "delivery_address_text",
            "dispatched_by", "dispatched_at",
        ]

    def get_delivery_address_detail(self, obj):
        if obj.delivery_address_id:
            addr = obj.delivery_address
            return {
                "id": addr.id,
                "name": addr.name,
                "city": addr.city,
                "state": addr.state,
                "text": obj.delivery_address_text,
            }
        return None

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None

    def get_dispatched_by_name(self, obj):
        if obj.dispatched_by:
            return obj.dispatched_by.get_full_name() or obj.dispatched_by.username
        return None


class CustomerDCItemWriteSerializer(serializers.ModelSerializer):
    """Write-only serializer for CDC items. packed_quantity is optional for loose items."""
    packed_quantity = serializers.DecimalField(max_digits=15, decimal_places=4, required=False)

    class Meta:
        model  = CustomerDCItem
        fields = [
            "packing_box", "product", "uom", "packed_quantity", "dc_quantity", "remarks",
            "num_boxes", "customer_product_code", "customer_po_number",
        ]


class CustomerDeliveryChallanWriteSerializer(serializers.ModelSerializer):
    items = CustomerDCItemWriteSerializer(many=True)

    class Meta:
        model  = CustomerDeliveryChallan
        fields = [
            "dc_date", "warehouse", "department",
            "customer", "delivery_address",
            "dispatch_type",
            "transport_name", "lr_number", "driver_name", "mbl_number",
            "remarks", "items",
        ]

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one item is required.")
        for item in value:
            dc_qty = item.get("dc_quantity", 0)
            packing_box = item.get("packing_box")
            if dc_qty <= 0:
                raise serializers.ValidationError("DC quantity must be greater than zero.")
            if packing_box is None:
                # Loose item: packed_quantity = dc_quantity (no pre-packing)
                item["packed_quantity"] = dc_qty
            else:
                packed_qty = item.get("packed_quantity", 0)
                if dc_qty > packed_qty:
                    raise serializers.ValidationError(
                        f"DC quantity {dc_qty} cannot exceed packed quantity {packed_qty}."
                    )
        return value

    def create(self, validated_data):
        request    = self.context.get("request")
        company    = getattr(request, "company", None)
        items_data = validated_data.pop("items", [])
        challan    = CustomerDeliveryChallan.objects.create(**validated_data, company=company)
        for item in items_data:
            item.pop("challan", None)
            CustomerDCItem.objects.create(challan=challan, **item)
        return challan

    def update(self, instance, validated_data):
        if instance.status not in ("draft", "confirmed"):
            raise serializers.ValidationError("Only draft or confirmed challans can be edited.")
        items_data = validated_data.pop("items", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item in items_data:
                item.pop("challan", None)
                CustomerDCItem.objects.create(challan=instance, **item)
        return instance


# ─── Job Work Challan ─────────────────────────────────────────────────────────

class JobWorkItemSerializer(serializers.ModelSerializer):
    product_name     = serializers.CharField(source="product.name", read_only=True)
    product_code     = serializers.CharField(source="product.product_code", read_only=True)
    uom_code         = serializers.CharField(source="uom.code", read_only=True)
    pending_quantity = serializers.DecimalField(max_digits=15, decimal_places=4, read_only=True)

    class Meta:
        model  = JobWorkItem
        fields = [
            "id", "challan",
            "product", "product_name", "product_code",
            "uom", "uom_code",
            "quantity_sent", "quantity_received", "pending_quantity",
            "remarks",
        ]
        read_only_fields = ["challan", "quantity_received"]


class JobWorkChallanSerializer(serializers.ModelSerializer):
    items                 = JobWorkItemSerializer(many=True, read_only=True)
    warehouse_name        = serializers.CharField(source="warehouse.name", read_only=True)
    department_name       = serializers.CharField(source="department.name", read_only=True)
    supplier_name         = serializers.CharField(source="supplier.name", read_only=True)
    sent_by_name          = serializers.CharField(source="sent_by.get_full_name", read_only=True)
    job_work_order_number = serializers.CharField(source="job_work_order.order_number", read_only=True, default=None)
    job_work_worker_name  = serializers.CharField(source="job_work_assignment.worker.name", read_only=True, default=None)

    class Meta:
        model  = JobWorkChallan
        fields = [
            "id", "dc_number", "dc_date",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "supplier", "supplier_name",
            "job_work_order", "job_work_order_number",
            "job_work_assignment", "job_work_worker_name",
            "status",
            "transport_name", "lr_number", "driver_name", "mbl_number",
            "remarks",
            "sent_by", "sent_by_name", "sent_at",
            "items",
            "created_at", "updated_at",
        ]
        read_only_fields = ["dc_number", "sent_by", "sent_at"]


class JobWorkChallanWriteSerializer(serializers.ModelSerializer):
    items = JobWorkItemSerializer(many=True)

    class Meta:
        model  = JobWorkChallan
        fields = [
            "dc_date", "warehouse", "department", "supplier",
            "job_work_order", "job_work_assignment",
            "transport_name", "lr_number", "driver_name", "mbl_number",
            "remarks", "items",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        company = getattr(request, "company", None)
        jwo = attrs.get("job_work_order")
        jwa = attrs.get("job_work_assignment")
        if company and jwo and jwo.company_id != company.id:
            raise serializers.ValidationError({"job_work_order": "Selected job work order belongs to another company."})
        if company and jwa and jwa.stage.job_order.company_id != company.id:
            raise serializers.ValidationError({"job_work_assignment": "Selected assignment belongs to another company."})
        if jwa and not jwo:
            attrs["job_work_order"] = jwa.stage.job_order
        return attrs

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one item is required.")
        for item in value:
            if item.get("quantity_sent", 0) <= 0:
                raise serializers.ValidationError("Quantity sent must be greater than zero.")
        return value

    def create(self, validated_data):
        request    = self.context.get("request")
        company    = getattr(request, "company", None)
        items_data = validated_data.pop("items", [])
        challan    = JobWorkChallan.objects.create(**validated_data, company=company)
        for item in items_data:
            item.pop("challan", None)
            JobWorkItem.objects.create(challan=challan, **item)
        return challan

    def update(self, instance, validated_data):
        if instance.status != "draft":
            raise serializers.ValidationError("Only draft challans can be edited.")
        items_data = validated_data.pop("items", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item in items_data:
                item.pop("challan", None)
                JobWorkItem.objects.create(challan=instance, **item)
        return instance


# ─── Job Work Receipt ─────────────────────────────────────────────────────────

class JobWorkReceiptItemSerializer(serializers.ModelSerializer):
    product_name    = serializers.CharField(source="job_work_item.product.name", read_only=True)
    product_code    = serializers.CharField(source="job_work_item.product.product_code", read_only=True)
    uom_code        = serializers.CharField(source="job_work_item.uom.code", read_only=True)
    quantity_sent   = serializers.DecimalField(
        source="job_work_item.quantity_sent", max_digits=15, decimal_places=4, read_only=True
    )
    already_received = serializers.DecimalField(
        source="job_work_item.quantity_received", max_digits=15, decimal_places=4, read_only=True
    )

    class Meta:
        model  = JobWorkReceiptItem
        fields = [
            "id", "receipt",
            "job_work_item",
            "product_name", "product_code", "uom_code",
            "quantity_sent", "already_received",
            "quantity_received", "remarks",
        ]
        read_only_fields = ["receipt"]


class JobWorkReceiptSerializer(serializers.ModelSerializer):
    items            = JobWorkReceiptItemSerializer(many=True)
    challan_number   = serializers.CharField(source="challan.dc_number", read_only=True)

    class Meta:
        model  = JobWorkReceipt
        fields = [
            "id", "receipt_number", "challan", "challan_number",
            "receipt_date", "remarks",
            "items",
            "created_at", "updated_at",
        ]
        read_only_fields = ["receipt_number"]

    @transaction.atomic
    def create(self, validated_data):
        request    = self.context.get("request")
        company    = getattr(request, "company", None)
        items_data = validated_data.pop("items", [])

        receipt = JobWorkReceipt.objects.create(**validated_data, company=company)

        challan = receipt.challan

        for item_data in items_data:
            item_data.pop("receipt", None)
            jw_item    = item_data["job_work_item"]
            qty_rcvd   = item_data["quantity_received"]

            JobWorkReceiptItem.objects.create(receipt=receipt, **item_data)

            # Update received quantity on the source item
            JobWorkItem.objects.filter(pk=jw_item.pk).update(
                quantity_received=jw_item.quantity_received + qty_rcvd
            )

            # Return stock to warehouse
            stock, _ = Stock.objects.get_or_create(
                company=company,
                warehouse=challan.warehouse,
                product=jw_item.product,
                uom=jw_item.uom,
                defaults={"quantity": 0},
            )
            Stock.objects.filter(pk=stock.pk).update(
                quantity=stock.quantity + qty_rcvd
            )
            StockLedgerEntry.objects.create(
                company=company,
                product=jw_item.product,
                warehouse=challan.warehouse,
                transaction_type="RETURN",
                quantity_in=qty_rcvd,
                quantity_out=0,
                uom=jw_item.uom,
                reference=f"JWR {receipt.receipt_number}",
                transaction_date=receipt.receipt_date,
                created_by=getattr(request, "user", None),
            )

        # Refresh items from DB to get updated received quantities
        challan.refresh_from_db()
        challan.update_receipt_status()

        return receipt
