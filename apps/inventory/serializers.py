# inventory/serializers.py
from rest_framework import serializers
from apps.inventory.models import (
    Warehouse,
    Department,
    EmployeeDepartmentAccess,
    DepartmentStock,
    Stock,
    GRNEntry,
    StockTransfer,
    StockTransferItem,
    StockLedgerEntry,
    StockOpening,
    StockOpeningItem,
)
from apps.product.models import Product, UnitOfMeasure


# ──────────────────────────────────────────────
# Warehouse
# ──────────────────────────────────────────────
class WarehouseSerializer(serializers.ModelSerializer):
    department_count = serializers.IntegerField(read_only=True)
    warehouse_type_display = serializers.CharField(
        source="get_warehouse_type_display", read_only=True
    )

    class Meta:
        model = Warehouse
        fields = [
            "id", "name", "code", "location", "address", "phone", "contact_person",
            "warehouse_type", "warehouse_type_display",
            "is_active", "department_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class WarehouseMinimalSerializer(serializers.ModelSerializer):
    warehouse_type_display = serializers.CharField(
        source="get_warehouse_type_display", read_only=True
    )

    class Meta:
        model = Warehouse
        fields = [
            "id", "name", "code", "location", "address", "phone", "contact_person",
            "warehouse_type", "warehouse_type_display",
        ]


# ──────────────────────────────────────────────
# Department
# ──────────────────────────────────────────────
class DepartmentSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    warehouse_code = serializers.CharField(source="warehouse.code", read_only=True)

    class Meta:
        model = Department
        fields = [
            "id", "warehouse", "warehouse_name", "warehouse_code",
            "name", "code", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        company = self.context["request"].company
        warehouse = attrs.get("warehouse") or (self.instance.warehouse if self.instance else None)
        code = attrs.get("code") or (self.instance.code if self.instance else None)
        qs = Department.objects.filter(company=company, warehouse=warehouse, code=code)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                {"code": "A department with this code already exists in the warehouse."}
            )
        return attrs


class DepartmentMinimalSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = Department
        fields = ["id", "name", "code", "warehouse_name"]


# ──────────────────────────────────────────────
# Employee Department Access
# ──────────────────────────────────────────────
class EmployeeDepartmentAccessSerializer(serializers.ModelSerializer):
    department_name     = serializers.CharField(source="department.name", read_only=True)
    department_code     = serializers.CharField(source="department.code", read_only=True)
    warehouse_name      = serializers.CharField(source="department.warehouse.name", read_only=True)
    username            = serializers.CharField(source="user.username", read_only=True)
    user_full_name      = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeDepartmentAccess
        fields = [
            "id", "user", "username", "user_full_name",
            "department", "department_name", "department_code", "warehouse_name",
            "can_view", "can_create", "can_edit", "can_report",
            "granted_at",
        ]
        read_only_fields = ["id", "granted_at"]

    def get_user_full_name(self, obj):
        return obj.user.get_full_name() or obj.user.username

    def validate(self, attrs):
        user = attrs.get("user") or (self.instance.user if self.instance else None)
        dept = attrs.get("department") or (self.instance.department if self.instance else None)
        qs = EmployeeDepartmentAccess.objects.filter(user=user, department=dept)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("This user already has access to this department.")
        return attrs


# ──────────────────────────────────────────────
# Stock
# ──────────────────────────────────────────────
class StockSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = Stock
        fields = [
            "id", "product", "product_name", "product_code",
            "warehouse", "warehouse_name",
            "quantity", "uom", "uom_code",
        ]


class DepartmentStockSerializer(serializers.ModelSerializer):
    product_name    = serializers.CharField(source="product.name", read_only=True)
    product_code    = serializers.CharField(source="product.product_code", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    uom_code        = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = DepartmentStock
        fields = [
            "id", "warehouse", "warehouse_name",
            "department", "department_name",
            "product", "product_name", "product_code",
            "quantity", "uom", "uom_code",
        ]


# ──────────────────────────────────────────────
# GRN Entry
# ──────────────────────────────────────────────
class GRNEntrySerializer(serializers.ModelSerializer):
    product_name    = serializers.CharField(source="product.name", read_only=True)
    product_code    = serializers.CharField(source="product.product_code", read_only=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    uom_code        = serializers.CharField(source="uom.code", read_only=True)
    supplier_name   = serializers.CharField(source="supplier.name", read_only=True)
    age_days        = serializers.SerializerMethodField()

    class Meta:
        model = GRNEntry
        fields = [
            "id", "grn_number", "entry_date",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "supplier", "supplier_name",
            "product", "product_name", "product_code",
            "batch_lot",
            "qty", "net_weight", "uom", "uom_code",
            "grn_price", "total_value",
            "age_days",
        ]

    def get_age_days(self, obj):
        from django.utils import timezone
        return (timezone.now().date() - obj.entry_date).days


# ──────────────────────────────────────────────
# Stock Transfer
# ──────────────────────────────────────────────
class StockTransferItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_code     = serializers.CharField(source="uom.code", read_only=True)
    box_number   = serializers.CharField(read_only=True)

    class Meta:
        model = StockTransferItem
        fields = [
            "id",
            "packing_box", "box_number",
            "product", "product_name", "product_code",
            "quantity", "net_weight", "uom", "uom_code",
            "remarks",
        ]


class StockTransferSerializer(serializers.ModelSerializer):
    items                = StockTransferItemSerializer(many=True)
    warehouse_name       = serializers.CharField(source="warehouse.name", read_only=True)
    to_warehouse_name    = serializers.CharField(source="to_warehouse.name", read_only=True)
    from_department_name = serializers.CharField(source="from_department.name", read_only=True)
    to_department_name   = serializers.CharField(source="to_department.name", read_only=True)

    class Meta:
        model = StockTransfer
        fields = [
            "id", "transfer_number", "transfer_type", "delivery_mode", "status",
            "warehouse", "warehouse_name",
            "to_warehouse", "to_warehouse_name",
            "from_department", "from_department_name",
            "to_department", "to_department_name",
            "transfer_date", "remarks",
            "items",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "transfer_number", "status", "created_at", "updated_at"]

    def validate(self, attrs):
        t_type = attrs.get("transfer_type") or (self.instance.transfer_type if self.instance else None)
        from_dept = attrs.get("from_department")
        to_dept = attrs.get("to_department")
        to_wh = attrs.get("to_warehouse")
        from_wh = attrs.get("warehouse") or (self.instance.warehouse if self.instance else None)

        if t_type == "DEPT_TO_DEPT":
            if not from_dept:
                raise serializers.ValidationError({"from_department": "Required for DEPT_TO_DEPT transfers."})
            if not to_dept:
                raise serializers.ValidationError({"to_department": "Required for DEPT_TO_DEPT transfers."})
            if from_dept.pk == to_dept.pk:
                raise serializers.ValidationError({"to_department": "Source and destination department must be different."})
        else:
            if from_dept and to_dept:
                raise serializers.ValidationError(
                    "Direct dept-to-dept transfer is not allowed. "
                    "Use two separate transfers via the warehouse."
                )
            if t_type == "WH_TO_WH":
                if not to_wh:
                    raise serializers.ValidationError({"to_warehouse": "WH_TO_WH transfer requires to_warehouse."})
                if from_wh and to_wh and from_wh.pk == to_wh.pk:
                    raise serializers.ValidationError({"to_warehouse": "Source and destination warehouse must be different."})
            if t_type == "DEPT_TO_WH" and not from_dept:
                raise serializers.ValidationError(
                    {"from_department": "Required for DEPT_TO_WH transfers."}
                )
            if t_type == "WH_TO_DEPT" and not to_dept:
                raise serializers.ValidationError(
                    {"to_department": "Required for WH_TO_DEPT transfers."}
                )
        return attrs

    def _save_items(self, transfer, items_data):
        for item_data in items_data:
            pb = item_data.get("packing_box")
            if pb and not item_data.get("box_number"):
                item_data["box_number"] = pb.box_number
            StockTransferItem.objects.create(transfer=transfer, **item_data)

    def create(self, validated_data):
        items_data = validated_data.pop("items")
        transfer = StockTransfer.objects.create(**validated_data)
        self._save_items(transfer, items_data)
        return transfer

    def update(self, instance, validated_data):
        items_data = validated_data.pop("items", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            self._save_items(instance, items_data)
        return instance


# ──────────────────────────────────────────────
# Opening Stock
# ──────────────────────────────────────────────
class StockOpeningItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    uom_code     = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model  = StockOpeningItem
        fields = [
            "id", "product", "product_name", "product_code",
            "quantity", "unit_price", "uom", "uom_code",
        ]


class StockOpeningSerializer(serializers.ModelSerializer):
    items           = StockOpeningItemSerializer(many=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    posted_by_name  = serializers.CharField(source="posted_by.username", read_only=True)

    class Meta:
        model  = StockOpening
        fields = [
            "id", "opening_number", "status",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "as_of_date", "remarks",
            "items",
            "posted_by", "posted_by_name", "posted_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "opening_number", "status",
            "posted_by", "posted_at", "created_at", "updated_at",
        ]

    def create(self, validated_data):
        items_data = validated_data.pop("items")
        opening = StockOpening.objects.create(**validated_data)
        for item_data in items_data:
            StockOpeningItem.objects.create(opening=opening, **item_data)
        return opening

    def update(self, instance, validated_data):
        if instance.status == "posted":
            raise serializers.ValidationError("Posted opening stock cannot be edited.")
        items_data = validated_data.pop("items", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                StockOpeningItem.objects.create(opening=instance, **item_data)
        return instance


# ──────────────────────────────────────────────
# Stock Ledger
# ──────────────────────────────────────────────
class StockLedgerSerializer(serializers.ModelSerializer):
    product_name    = serializers.CharField(source="product.name", read_only=True)
    product_code    = serializers.CharField(source="product.product_code", read_only=True)
    warehouse_name  = serializers.CharField(source="warehouse.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    uom_code        = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = StockLedgerEntry
        fields = [
            "id", "transaction_type", "reference",
            "product", "product_name", "product_code",
            "warehouse", "warehouse_name",
            "department", "department_name",
            "quantity_in", "quantity_out", "unit_price",
            "uom", "uom_code",
            "transaction_date", "batch",
            "created_at",
        ]
