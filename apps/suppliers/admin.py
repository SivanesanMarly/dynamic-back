from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import Supplier, SupplierContact, SupplierAddress, SupplierLedger, SupplierLedgerEntry


class SupplierContactInline(admin.TabularInline):
    model = SupplierContact
    extra = 0
    fields = ["name", "designation", "email", "phone", "is_primary"]


class SupplierAddressInline(admin.TabularInline):
    model = SupplierAddress
    extra = 0
    fields = ["address_type", "name", "address_line1", "address_line2", "city", "state", "country", "postal_code", "gst_no", "is_default"]


@admin.register(Supplier)
class SupplierAdmin(CompanyAwareAdmin):
    list_display = ["supplier_code", "name", "status", "phone", "email", "tax_number", "is_deleted"]
    list_filter = ["status", "is_deleted", "is_tax_registered"]
    search_fields = ["supplier_code", "name", "legal_name", "email", "tax_number"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    inlines = [SupplierContactInline, SupplierAddressInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = Supplier.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(SupplierContact)
class SupplierContactAdmin(admin.ModelAdmin):
    list_display = ["name", "supplier", "designation", "phone", "email", "is_primary"]
    list_filter = ["is_primary"]
    search_fields = ["name", "supplier__name", "email", "phone"]
    raw_id_fields = ["supplier"]


@admin.register(SupplierAddress)
class SupplierAddressAdmin(admin.ModelAdmin):
    list_display = ["supplier", "address_type", "name", "city", "state", "country", "is_default"]
    list_filter = ["address_type", "is_default"]
    search_fields = ["supplier__name", "name", "city", "state"]
    raw_id_fields = ["supplier"]


@admin.register(SupplierLedger)
class SupplierLedgerAdmin(admin.ModelAdmin):
    list_display = ["supplier", "opening_balance", "current_balance"]
    search_fields = ["supplier__name", "supplier__supplier_code"]
    raw_id_fields = ["supplier"]
    readonly_fields = ["current_balance"]

    def current_balance(self, obj):
        return obj.current_balance
    current_balance.short_description = "Current Balance"


@admin.register(SupplierLedgerEntry)
class SupplierLedgerEntryAdmin(admin.ModelAdmin):
    list_display = ["ledger", "entry_type", "reference_number", "entry_date", "debit_amount", "credit_amount"]
    list_filter = ["entry_type", "entry_date"]
    search_fields = ["reference_number", "ledger__supplier__name"]
    raw_id_fields = ["ledger"]
    readonly_fields = ["entry_date"]
