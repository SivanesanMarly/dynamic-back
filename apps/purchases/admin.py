from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import (
    PurchaseOrder, PurchaseOrderItem, PurchaseOrderDeliverySchedule,
    GoodsReceiptNote, GoodsReceiptNoteItem,
    PurchaseInvoice, PurchaseInvoiceItem, PurchaseInvoiceCharge,
    PurchasePayment, PurchaseReturn, PurchaseReturnItem,
    DebitNote, DebitNoteItem, DebitNoteCharge,
)


# ── Purchase Order ─────────────────────────────────────────────
class PurchaseOrderItemInline(admin.TabularInline):
    model = PurchaseOrderItem
    extra = 0
    fields = ["product", "uom", "quantity", "rate", "amount", "tax_amount"]
    raw_id_fields = ["product", "uom"]
    readonly_fields = ["amount", "tax_amount"]


@admin.action(description="Confirm GRN")
def confirm_grn(modeladmin, request, queryset):
    for grn in queryset:
        grn.confirm_receipt(user=request.user)


@admin.action(description="Cancel GRN")
def cancel_grn(modeladmin, request, queryset):
    for grn in queryset:
        grn.cancel_receipt(user=request.user)


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(CompanyAwareAdmin):
    list_display = ["order_number", "supplier", "status", "source", "order_date", "expected_delivery", "is_deleted"]
    list_filter = ["status", "source", "is_deleted", "order_date"]
    search_fields = ["order_number", "supplier__name", "supplier__supplier_code"]
    raw_id_fields = ["supplier", "approved_by", "source_sales_order"]
    readonly_fields = ["order_number", "created_at", "updated_at", "deleted_at", "approved_at"]
    inlines = [PurchaseOrderItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = PurchaseOrder.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Goods Receipt Note ─────────────────────────────────────────
class GoodsReceiptNoteItemInline(admin.TabularInline):
    model = GoodsReceiptNoteItem
    extra = 0
    fields = ["product", "uom", "quantity_received", "net_weight", "grn_price", "batch_lot"]
    raw_id_fields = ["product", "uom"]


@admin.register(GoodsReceiptNote)
class GoodsReceiptNoteAdmin(CompanyAwareAdmin):
    list_display = ["grn_number", "supplier", "purchase_order", "status", "received_date", "warehouse"]
    list_filter = ["status", "received_date"]
    search_fields = ["grn_number", "supplier__name"]
    raw_id_fields = ["supplier", "purchase_order", "warehouse", "department", "approved_by"]
    readonly_fields = ["grn_number", "received_date", "approved_at"]
    inlines = [GoodsReceiptNoteItemInline]
    actions = [confirm_grn, cancel_grn, force_delete_selected]


# ── Purchase Invoice ───────────────────────────────────────────
class PurchaseInvoiceItemInline(admin.TabularInline):
    model = PurchaseInvoiceItem
    extra = 0
    fields = ["product", "uom", "quantity", "rate", "amount", "tax_amount"]
    raw_id_fields = ["product", "uom"]
    readonly_fields = ["amount", "tax_amount"]


class PurchaseInvoiceChargeInline(admin.TabularInline):
    model = PurchaseInvoiceCharge
    extra = 0
    fields = ["name", "charge_type", "calculation_type", "rate", "amount", "total_amount"]
    readonly_fields = ["total_amount"]


@admin.register(PurchaseInvoice)
class PurchaseInvoiceAdmin(CompanyAwareAdmin):
    list_display = ["invoice_number", "supplier", "status", "payment_approval_status", "invoice_date", "grand_total", "is_deleted"]
    list_filter = ["status", "payment_approval_status", "is_deleted", "invoice_date"]
    search_fields = ["invoice_number", "supplier__name", "supplier_invoice_number"]
    raw_id_fields = ["supplier", "grn", "verified_by", "payment_approved_by"]
    readonly_fields = [
        "invoice_number", "total_amount", "tax_amount", "charges_total", "grand_total",
        "created_at", "updated_at", "deleted_at", "verified_at", "payment_approved_at",
    ]
    inlines = [PurchaseInvoiceItemInline, PurchaseInvoiceChargeInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = PurchaseInvoice.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Purchase Payment ───────────────────────────────────────────
@admin.register(PurchasePayment)
class PurchasePaymentAdmin(admin.ModelAdmin):
    list_display = ["id", "supplier", "payment_date", "payment_mode", "amount", "tds_amount", "reference_number"]
    list_filter = ["payment_mode", "payment_date"]
    search_fields = ["supplier__name", "reference_number"]
    raw_id_fields = ["supplier", "invoice", "debit_note", "created_by"]
    actions = [force_delete_selected]


# ── Purchase Return ────────────────────────────────────────────
class PurchaseReturnItemInline(admin.TabularInline):
    model = PurchaseReturnItem
    extra = 0
    fields = ["grn_item", "product", "uom", "quantity", "rate", "amount"]
    raw_id_fields = ["grn_item", "product", "uom"]
    readonly_fields = ["amount"]


@admin.register(PurchaseReturn)
class PurchaseReturnAdmin(CompanyAwareAdmin):
    list_display = ["return_number", "supplier", "grn", "status", "return_date", "is_deleted"]
    list_filter = ["status", "is_deleted"]
    search_fields = ["return_number", "supplier__name"]
    raw_id_fields = ["supplier", "grn", "invoice", "warehouse"]
    readonly_fields = ["return_number", "created_at", "updated_at", "deleted_at"]
    inlines = [PurchaseReturnItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = PurchaseReturn.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


# ── Debit Note ─────────────────────────────────────────────────
class DebitNoteItemInline(admin.TabularInline):
    model = DebitNoteItem
    extra = 0
    fields = ["product", "description", "uom", "quantity", "rate", "amount", "tax_amount"]
    raw_id_fields = ["product", "uom"]
    readonly_fields = ["amount", "tax_amount"]


class DebitNoteChargeInline(admin.TabularInline):
    model = DebitNoteCharge
    extra = 0
    fields = ["name", "charge_type", "calculation_type", "rate", "amount", "total_amount"]
    readonly_fields = ["total_amount"]


@admin.register(DebitNote)
class DebitNoteAdmin(CompanyAwareAdmin):
    list_display = ["debit_note_number", "supplier", "status", "total_amount", "grand_total", "is_deleted"]
    list_filter = ["status", "is_deleted"]
    search_fields = ["debit_note_number", "supplier__name"]
    raw_id_fields = ["supplier", "purchase_return", "invoice"]
    readonly_fields = [
        "debit_note_number", "total_amount", "tax_amount", "charges_total", "grand_total",
        "created_at", "updated_at", "deleted_at",
    ]
    inlines = [DebitNoteItemInline, DebitNoteChargeInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = DebitNote.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
