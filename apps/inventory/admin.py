from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import (
    Warehouse, Department, EmployeeDepartmentAccess,
    DepartmentStock, Stock, GRNEntry,
    StockTransfer, StockTransferItem, StockMovement,
    StockLedgerEntry, StockOpening, StockOpeningItem, StockReservation,
)


@admin.register(Warehouse)
class WarehouseAdmin(CompanyAwareAdmin):
    list_display = ["code", "name", "location", "is_active", "is_deleted"]
    search_fields = ["name", "code", "location"]
    list_filter = ["is_active", "is_deleted"]
    readonly_fields = ["created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = Warehouse.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(Department)
class DepartmentAdmin(CompanyAwareAdmin):
    list_display = ["code", "name", "warehouse", "is_active", "is_deleted"]
    search_fields = ["name", "code", "warehouse__name"]
    list_filter = ["is_active", "is_deleted", "warehouse"]
    readonly_fields = ["created_at", "updated_at"]
    raw_id_fields = ["warehouse"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = Department.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(EmployeeDepartmentAccess)
class EmployeeDepartmentAccessAdmin(CompanyAwareAdmin):
    list_display = ["user", "department", "can_view", "can_create", "can_edit", "can_report", "granted_at"]
    list_filter = ["can_view", "can_create", "can_edit", "can_report"]
    search_fields = ["user__username", "user__email", "department__name"]
    raw_id_fields = ["user", "department", "granted_by"]
    readonly_fields = ["granted_at"]


@admin.register(DepartmentStock)
class DepartmentStockAdmin(CompanyAwareAdmin):
    list_display = ["department", "warehouse", "product", "quantity", "uom"]
    search_fields = ["product__name", "product__product_code", "department__name", "warehouse__name"]
    list_filter = ["warehouse", "department"]
    raw_id_fields = ["warehouse", "department", "product", "uom"]


@admin.register(Stock)
class StockAdmin(CompanyAwareAdmin):
    list_display = ["product", "warehouse", "quantity", "uom"]
    search_fields = ["product__name", "product__product_code", "warehouse__name"]
    list_filter = ["warehouse"]
    raw_id_fields = ["product", "warehouse", "uom"]


@admin.register(GRNEntry)
class GRNEntryAdmin(CompanyAwareAdmin):
    list_display = ["grn_number", "supplier", "warehouse", "department", "product", "qty", "uom", "entry_date"]
    list_filter = ["warehouse", "department", "entry_date"]
    search_fields = ["grn_number", "supplier__name", "product__name"]
    raw_id_fields = ["warehouse", "department", "supplier", "product", "batch", "uom"]
    readonly_fields = ["created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = GRNEntry.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


class StockTransferItemInline(admin.TabularInline):
    model = StockTransferItem
    extra = 0
    fields = ["product", "uom", "quantity", "net_weight", "packing_box", "remarks"]
    raw_id_fields = ["product", "uom", "packing_box"]


@admin.register(StockTransfer)
class StockTransferAdmin(CompanyAwareAdmin):
    list_display = ["transfer_number", "transfer_type", "status", "warehouse", "transfer_date", "delivery_mode"]
    list_filter = ["transfer_type", "status", "delivery_mode", "warehouse"]
    search_fields = ["transfer_number"]
    raw_id_fields = ["warehouse", "to_warehouse", "from_department", "to_department"]
    readonly_fields = ["transfer_number", "created_at", "updated_at"]
    inlines = [StockTransferItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = StockTransfer.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(StockMovement)
class StockMovementAdmin(CompanyAwareAdmin):
    list_display = ["movement_type", "product", "from_warehouse", "to_warehouse", "from_department", "to_department", "quantity"]
    list_filter = ["movement_type", "from_warehouse", "to_warehouse"]
    search_fields = ["product__name", "product__product_code"]
    raw_id_fields = ["product", "from_warehouse", "to_warehouse", "from_department", "to_department"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = StockMovement.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(StockLedgerEntry)
class StockLedgerEntryAdmin(CompanyAwareAdmin):
    list_display = ["reference", "transaction_type", "product", "warehouse", "department", "quantity_in", "quantity_out", "uom", "transaction_date"]
    list_filter = ["transaction_type", "warehouse", "transaction_date"]
    search_fields = ["reference", "product__name", "product__product_code"]
    raw_id_fields = ["product", "warehouse", "department", "uom", "created_by"]
    readonly_fields = ["created_at"]


class StockOpeningItemInline(admin.TabularInline):
    model = StockOpeningItem
    extra = 0
    fields = ["product", "quantity", "unit_price", "uom"]
    raw_id_fields = ["product", "uom"]


@admin.register(StockOpening)
class StockOpeningAdmin(CompanyAwareAdmin):
    list_display = ["opening_number", "warehouse", "department", "as_of_date", "status"]
    list_filter = ["status", "warehouse"]
    search_fields = ["opening_number", "warehouse__name"]
    raw_id_fields = ["warehouse", "department", "posted_by"]
    readonly_fields = ["opening_number", "created_at", "updated_at", "posted_at"]
    inlines = [StockOpeningItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = StockOpening.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(StockReservation)
class StockReservationAdmin(CompanyAwareAdmin):
    list_display = ["sales_order", "product", "uom", "reserved_qty", "is_released", "released_at"]
    list_filter = ["is_released"]
    search_fields = ["product__name", "notes"]
    raw_id_fields = ["sales_order", "sales_order_item", "product", "uom", "released_by"]
    readonly_fields = ["released_at", "created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = StockReservation.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
