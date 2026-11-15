from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import (
    PackingBox, PackingBoxItem,
    CustomerDeliveryChallan, CustomerDCItem,
    JobWorkChallan, JobWorkItem, JobWorkReceipt, JobWorkReceiptItem,
)


# ── Packing Box ────────────────────────────────────────────────
class PackingBoxItemInline(admin.TabularInline):
    model = PackingBoxItem
    extra = 0
    fields = ["product", "uom", "quantity", "remarks"]
    raw_id_fields = ["product", "uom"]


@admin.register(PackingBox)
class PackingBoxAdmin(CompanyAwareAdmin):
    list_display = ["box_number", "barcode", "category", "warehouse", "department", "status", "packed_by", "is_deleted"]
    list_filter = ["status", "is_deleted", "warehouse", "category"]
    search_fields = ["box_number", "barcode", "category__name"]
    raw_id_fields = ["category", "warehouse", "department", "packed_by"]
    readonly_fields = ["box_number", "barcode", "created_at", "updated_at", "deleted_at", "packed_at"]
    inlines = [PackingBoxItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = PackingBox.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Customer Delivery Challan ──────────────────────────────────
class CustomerDCItemInline(admin.TabularInline):
    model = CustomerDCItem
    extra = 0
    fields = ["product", "uom", "packed_quantity", "dc_quantity", "packing_box", "num_boxes", "customer_product_code", "customer_po_number", "remarks"]
    raw_id_fields = ["product", "uom", "packing_box"]
    readonly_fields = ["packed_quantity"]


@admin.register(CustomerDeliveryChallan)
class CustomerDeliveryChallanAdmin(CompanyAwareAdmin):
    list_display = ["dc_number", "customer_name", "warehouse", "dc_date", "status", "is_deleted"]
    list_filter = ["status", "is_deleted", "dc_date"]
    search_fields = ["dc_number", "customer_name", "lr_number", "transport_name"]
    raw_id_fields = ["warehouse", "department", "customer", "delivery_address", "sales_invoice", "dispatched_by"]
    readonly_fields = ["dc_number", "customer_name", "delivery_address_text", "created_at", "updated_at", "deleted_at", "dispatched_at", "delivered_at"]
    inlines = [CustomerDCItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = CustomerDeliveryChallan.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Job Work Challan ───────────────────────────────────────────
class JobWorkItemInline(admin.TabularInline):
    model = JobWorkItem
    extra = 0
    fields = ["product", "uom", "quantity_sent", "quantity_received", "remarks"]
    raw_id_fields = ["product", "uom"]
    readonly_fields = ["quantity_received"]


@admin.register(JobWorkChallan)
class JobWorkChallanAdmin(CompanyAwareAdmin):
    list_display = ["dc_number", "supplier", "warehouse", "dc_date", "status", "is_deleted"]
    list_filter = ["status", "is_deleted", "dc_date"]
    search_fields = ["dc_number", "supplier__name", "lr_number"]
    raw_id_fields = ["warehouse", "department", "supplier", "sent_by"]
    readonly_fields = ["dc_number", "created_at", "updated_at", "deleted_at", "sent_at"]
    inlines = [JobWorkItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = JobWorkChallan.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Job Work Receipt ───────────────────────────────────────────
class JobWorkReceiptItemInline(admin.TabularInline):
    model = JobWorkReceiptItem
    extra = 0
    fields = ["job_work_item", "quantity_received", "remarks"]
    raw_id_fields = ["job_work_item"]


@admin.register(JobWorkReceipt)
class JobWorkReceiptAdmin(CompanyAwareAdmin):
    list_display = ["receipt_number", "challan", "receipt_date", "is_deleted"]
    list_filter = ["is_deleted", "receipt_date"]
    search_fields = ["receipt_number", "challan__dc_number"]
    raw_id_fields = ["challan"]
    readonly_fields = ["receipt_number", "created_at", "updated_at", "deleted_at"]
    inlines = [JobWorkReceiptItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = JobWorkReceipt.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
