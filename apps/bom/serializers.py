from decimal import Decimal

from rest_framework import serializers

from apps.bom.models import (
    BOM, BOMItem,
    ItemAttribute, ItemAttributeValue,
    ItemVariant, ItemVariantValue,
)
from apps.product.models import Product


# ======================================================================
# ItemAttribute
# ======================================================================

class ItemAttributeSerializer(serializers.ModelSerializer):
    value_count = serializers.SerializerMethodField()

    class Meta:
        model = ItemAttribute
        fields = [
            "id", "name", "code", "sort_order", "description",
            "is_active", "value_count",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_value_count(self, obj) -> int:
        return obj.values.filter(is_deleted=False).count()


# ======================================================================
# ItemAttributeValue
# ======================================================================

class ItemAttributeValueSerializer(serializers.ModelSerializer):
    attribute_name = serializers.CharField(source="attribute.name", read_only=True)
    attribute_code = serializers.CharField(source="attribute.code", read_only=True)

    class Meta:
        model = ItemAttributeValue
        fields = [
            "id", "attribute", "attribute_name", "attribute_code",
            "value", "code", "sort_order",
            "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


# ======================================================================
# ItemVariant — through-table line (for nested display)
# ======================================================================

class ItemVariantValueSerializer(serializers.ModelSerializer):
    attribute_id = serializers.IntegerField(source="attribute_value.attribute.id", read_only=True)
    attribute_name = serializers.CharField(source="attribute_value.attribute.name", read_only=True)
    attribute_code = serializers.CharField(source="attribute_value.attribute.code", read_only=True)
    value = serializers.CharField(source="attribute_value.value", read_only=True)
    value_code = serializers.CharField(source="attribute_value.code", read_only=True)

    class Meta:
        model = ItemVariantValue
        fields = [
            "id", "attribute_value",
            "attribute_id", "attribute_name", "attribute_code",
            "value", "value_code",
        ]


# ======================================================================
# ItemVariant — read
# ======================================================================

class ItemVariantReadSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    attributes = ItemVariantValueSerializer(
        source="variant_values", many=True, read_only=True
    )
    active_bom_code = serializers.SerializerMethodField()

    class Meta:
        model = ItemVariant
        fields = [
            "id",
            "product", "product_name", "product_code",
            "variant_code", "variant_name",
            "sort_order", "notes",
            "is_active",
            "attributes",
            "active_bom_code",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "variant_name", "created_at", "updated_at"]

    def get_active_bom_code(self, obj) -> str | None:
        bom = obj.boms.filter(is_active=True, is_deleted=False).first()
        return bom.bom_code if bom else None


# ======================================================================
# ItemVariant — write (create / update)
# ======================================================================

class ItemVariantValueWriteSerializer(serializers.Serializer):
    attribute_value_id = serializers.IntegerField()


class ItemVariantWriteSerializer(serializers.ModelSerializer):
    attribute_values = ItemVariantValueWriteSerializer(many=True, write_only=True)

    class Meta:
        model = ItemVariant
        fields = [
            "product", "variant_code",
            "sort_order", "notes",
            "attribute_values",
        ]

    def validate_product(self, product):
        if product.product_type not in ("finished", "semi"):
            raise serializers.ValidationError(
                "Only finished or semi-finished products can have variants."
            )
        return product

    def validate_attribute_values(self, values):
        if not values:
            raise serializers.ValidationError(
                "At least one attribute value is required."
            )
        ids = [v["attribute_value_id"] for v in values]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Duplicate attribute values provided.")
        return values


# ======================================================================
# BOMItem
# ======================================================================

class BOMItemReadSerializer(serializers.ModelSerializer):
    raw_material_name = serializers.CharField(source="raw_material.name", read_only=True)
    raw_material_code = serializers.CharField(source="raw_material.product_code", read_only=True)
    raw_material_type = serializers.CharField(
        source="raw_material.get_product_type_display", read_only=True
    )
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    supplier_code = serializers.CharField(source="supplier.supplier_code", read_only=True)
    weight_percentage = serializers.SerializerMethodField()
    pieces_per_unit = serializers.SerializerMethodField()
    units_per_1000 = serializers.SerializerMethodField()

    class Meta:
        model = BOMItem
        fields = [
            "id",
            "raw_material", "raw_material_name", "raw_material_code", "raw_material_type",
            "supplier", "supplier_name", "supplier_code",
            "input_qty", "output_pieces", "wastage_percent",
            "weight_grams", "uom", "weight_percentage",
            "pieces_per_unit", "units_per_1000",
            "remarks",
        ]

    def get_weight_percentage(self, obj) -> str:
        if obj.uom != "g":
            return "—"
        total = obj.bom.total_weight_grams
        if total and total > 0:
            return str((obj.weight_grams / total * 100).quantize(Decimal("0.01")))
        return "0.00"

    def get_pieces_per_unit(self, obj) -> str:
        if obj.weight_grams and obj.weight_grams > 0:
            return str((Decimal("1") / obj.weight_grams).quantize(Decimal("0.01")))
        return "0"

    def get_units_per_1000(self, obj) -> str:
        if obj.weight_grams and obj.weight_grams > 0:
            return str((obj.weight_grams * Decimal("1000")).quantize(Decimal("0.001")))
        return "0"


class BOMItemWriteSerializer(serializers.Serializer):
    raw_material_id = serializers.IntegerField()
    supplier_id = serializers.IntegerField(required=False, allow_null=True)
    input_qty = serializers.DecimalField(max_digits=14, decimal_places=4, required=False)
    output_pieces = serializers.DecimalField(max_digits=14, decimal_places=4, required=False)
    wastage_percent = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, default=Decimal("0")
    )
    weight_grams = serializers.DecimalField(
        max_digits=16, decimal_places=6, required=False
    )
    uom = serializers.CharField(max_length=10, default="PCS")
    remarks = serializers.CharField(max_length=255, allow_blank=True, default="")

    def validate(self, attrs):
        input_qty = attrs.get("input_qty")
        output_pieces = attrs.get("output_pieces")
        wastage = attrs.get("wastage_percent", Decimal("0"))
        weight = attrs.get("weight_grams")

        if wastage < Decimal("0") or wastage >= Decimal("100"):
            raise serializers.ValidationError(
                {"wastage_percent": "Wastage percentage must be between 0 and 99.99%."}
            )

        if input_qty is not None and output_pieces is not None:
            if input_qty <= Decimal("0"):
                raise serializers.ValidationError(
                    {"input_qty": "Input quantity must be greater than zero."}
                )
            if output_pieces <= Decimal("0"):
                raise serializers.ValidationError(
                    {"output_pieces": "Output pieces must be greater than zero."}
                )
            attrs["weight_grams"] = BOMItem.compute_per_piece(input_qty, output_pieces, wastage)
        elif weight is not None:
            if weight <= Decimal("0"):
                raise serializers.ValidationError(
                    {"weight_grams": "Quantity must be greater than zero."}
                )
            attrs["input_qty"] = weight.quantize(Decimal("0.0001")) if weight >= Decimal("0.0001") else Decimal("1")
            attrs["output_pieces"] = (
                Decimal("1")
                if weight >= Decimal("0.0001")
                else (Decimal("1") / weight).quantize(Decimal("0.0001"))
            )
            attrs["wastage_percent"] = Decimal("0")
        else:
            raise serializers.ValidationError(
                "Provide either (input_qty and output_pieces) or weight_grams."
            )

        return attrs


# ======================================================================
# BOM — read
# ======================================================================

class BOMReadSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source="item.name", read_only=True)
    item_code = serializers.CharField(source="item.product_code", read_only=True)
    item_type = serializers.CharField(source="item.get_product_type_display", read_only=True)
    item_variant_name = serializers.CharField(source="item_variant.variant_name", read_only=True)
    item_variant_code = serializers.CharField(source="item_variant.variant_code", read_only=True)
    variant_attributes = serializers.SerializerMethodField()
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    supplier_code = serializers.CharField(source="supplier.supplier_code", read_only=True)
    customer_details = serializers.SerializerMethodField()

    bom_items = BOMItemReadSerializer(many=True, read_only=True)
    raw_material_count = serializers.SerializerMethodField()

    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta:
        model = BOM
        fields = [
            "id", "bom_code", "version",
            "item", "item_name", "item_code", "item_type",
            "item_variant", "item_variant_name", "item_variant_code",
            "variant_attributes",
            "supplier", "supplier_name", "supplier_code",
            "customers", "customer_details",
            "total_weight_grams", "raw_material_count",
            "bom_items",
            "remarks", "is_active",
            "created_at", "updated_at",
            "created_by", "created_by_name",
            "updated_by", "updated_by_name",
        ]

    def get_raw_material_count(self, obj) -> int:
        return obj.bom_items.count()

    def get_variant_attributes(self, obj) -> list:
        if not obj.item_variant_id:
            return []
        return [
            {
                "attribute": vv.attribute_value.attribute.name,
                "value": vv.attribute_value.value,
            }
            for vv in obj.item_variant.variant_values.select_related(
                "attribute_value__attribute"
            ).order_by("attribute_value__attribute__sort_order")
        ]

    def get_created_by_name(self, obj) -> str | None:
        return obj.created_by.get_full_name() if obj.created_by_id else None

    def get_updated_by_name(self, obj) -> str | None:
        return obj.updated_by.get_full_name() if obj.updated_by_id else None

    def _can_see_clients(self) -> bool:
        request = self.context.get("request")
        if not request or not getattr(request, "user", None):
            return False
        from apps.core.client_access import can_view_client_details

        return can_view_client_details(request.user, getattr(request, "company", None))

    def get_customer_details(self, obj) -> list:
        if not self._can_see_clients():
            return []
        return [
            {"id": c.id, "name": c.name, "customer_code": c.customer_code}
            for c in obj.customers.filter(is_deleted=False)
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self._can_see_clients():
            data["customers"] = []
            data["customer_details"] = []
        return data


# ======================================================================
# BOM — write
# ======================================================================

class BOMWriteSerializer(serializers.Serializer):
    item_id = serializers.IntegerField()
    item_variant_id = serializers.IntegerField(required=False, allow_null=True)
    supplier_id = serializers.IntegerField(required=False, allow_null=True)
    customer_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, allow_empty=True, default=list
    )
    bom_items = BOMItemWriteSerializer(many=True)
    remarks = serializers.CharField(allow_blank=True, default="")

    def validate_bom_items(self, value):
        if not value:
            raise serializers.ValidationError("At least one raw material is required.")
        ids = [d["raw_material_id"] for d in value]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Duplicate raw materials in BOM items.")
        return value


class BOMUpdateSerializer(serializers.Serializer):
    item_variant_id = serializers.IntegerField(required=False, allow_null=True)
    supplier_id = serializers.IntegerField(required=False, allow_null=True)
    customer_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, allow_empty=True
    )
    bom_items = BOMItemWriteSerializer(many=True, required=False)
    remarks = serializers.CharField(allow_blank=True, required=False)

    def validate_bom_items(self, value):
        if value is not None and not value:
            raise serializers.ValidationError("At least one raw material is required.")
        if value:
            ids = [d["raw_material_id"] for d in value]
            if len(ids) != len(set(ids)):
                raise serializers.ValidationError("Duplicate raw materials in BOM items.")
        return value


# ======================================================================
# Action input serializers
# ======================================================================

class BOMCopyToVariantSerializer(serializers.Serializer):
    target_variant_id = serializers.IntegerField(
        help_text="PK of the target ItemVariant (must belong to the same product)."
    )


class BOMCopyToItemSerializer(serializers.Serializer):
    target_item_id = serializers.IntegerField(
        help_text="PK of the target finished/semi-finished Product."
    )
    target_variant_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="Optional PK of ItemVariant belonging to the target item.",
    )


class BOMCopyWithSupplierSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="PK of the new Supplier to link to the copied BOM (optional).",
    )
