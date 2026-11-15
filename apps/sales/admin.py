from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import CustomerItemRate, SalesInvoice, SalesInvoiceItem, SalesInvoiceCharge, SalesOrder, SalesOrderItem


@admin.register(CustomerItemRate)
class CustomerItemRateAdmin(CompanyAwareAdmin):
    list_display = ["customer", "product", "uom", "rate", "effective_from", "effective_to", "is_deleted"]
    list_filter = ["is_deleted", "effective_from"]
    search_fields = ["customer__name", "product__name", "product__product_code"]
    raw_id_fields = ["customer", "product", "uom"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = CustomerItemRate.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


class SalesInvoiceItemInline(admin.TabularInline):
    model = SalesInvoiceItem
    extra = 0
    fields = ["product", "uom", "quantity", "rate", "discount_percent", "amount", "tax_amount", "remarks"]
    raw_id_fields = ["product", "uom"]
    readonly_fields = ["amount", "tax_amount"]


class SalesInvoiceChargeInline(admin.TabularInline):
    model = SalesInvoiceCharge
    extra = 0
    fields = ["name", "charge_type", "calculation_type", "rate", "amount", "tax_amount", "total_amount"]
    readonly_fields = ["amount", "tax_amount", "total_amount"]


@admin.register(SalesInvoice)
class SalesInvoiceAdmin(CompanyAwareAdmin):
    list_display = ["invoice_number", "customer_name", "status", "invoice_date", "grand_total", "is_deleted"]
    list_filter = ["status", "is_deleted", "invoice_date"]
    search_fields = ["invoice_number", "customer_name", "customer_gstin"]
    raw_id_fields = ["customer", "posted_by", "cancelled_by"]
    readonly_fields = [
        "invoice_number", "customer_name", "customer_address", "customer_gstin",
        "subtotal", "tax_total", "charges_total", "round_off", "grand_total",
        "created_at", "updated_at", "deleted_at", "posted_at", "cancelled_at",
    ]
    inlines = [SalesInvoiceItemInline, SalesInvoiceChargeInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = SalesInvoice.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


class SalesOrderItemInline(admin.TabularInline):
    model = SalesOrderItem
    extra = 0
    fields = ["item", "item_variant", "uom", "quantity", "rate", "amount", "remarks"]
    raw_id_fields = ["item", "item_variant", "uom"]
    readonly_fields = ["amount"]


@admin.register(SalesOrder)
class SalesOrderAdmin(CompanyAwareAdmin):
    list_display = ["order_number", "customer", "status", "order_date", "delivery_date", "priority", "is_deleted"]
    list_filter = ["status", "priority", "is_deleted", "order_date"]
    search_fields = ["order_number", "customer__name"]
    raw_id_fields = ["customer"]
    readonly_fields = ["order_number", "created_at", "updated_at", "deleted_at"]
    inlines = [SalesOrderItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = SalesOrder.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
