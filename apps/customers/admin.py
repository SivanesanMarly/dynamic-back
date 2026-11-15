from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import Customer, CustomerContact, CustomerAddress, CustomerLedger, CustomerLedgerEntry


class CustomerContactInline(admin.TabularInline):
    model = CustomerContact
    extra = 0
    fields = ["name", "designation", "email", "phone", "is_primary"]


class CustomerAddressInline(admin.TabularInline):
    model = CustomerAddress
    extra = 0
    fields = ["address_type", "name", "address_line1", "address_line2", "city", "state", "country", "postal_code", "gst_no", "is_default"]


@admin.register(Customer)
class CustomerAdmin(CompanyAwareAdmin):
    list_display = ["customer_code", "name", "phone", "email", "status", "is_deleted"]
    search_fields = ["customer_code", "name", "email", "phone", "tax_number"]
    list_filter = ["status", "is_deleted"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    inlines = [CustomerContactInline, CustomerAddressInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = Customer.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(CustomerContact)
class CustomerContactAdmin(admin.ModelAdmin):
    list_display = ["name", "customer", "designation", "phone", "email", "is_primary"]
    list_filter = ["is_primary"]
    search_fields = ["name", "customer__name", "email", "phone"]
    raw_id_fields = ["customer"]


@admin.register(CustomerAddress)
class CustomerAddressAdmin(admin.ModelAdmin):
    list_display = ["customer", "address_type", "name", "city", "state", "country", "is_default"]
    list_filter = ["address_type", "is_default"]
    search_fields = ["customer__name", "name", "city", "state"]
    raw_id_fields = ["customer"]


@admin.register(CustomerLedger)
class CustomerLedgerAdmin(admin.ModelAdmin):
    list_display = ["customer", "opening_balance"]
    raw_id_fields = ["customer"]
    readonly_fields = ["current_balance"]

    def current_balance(self, obj):
        return obj.current_balance
    current_balance.short_description = "Current Balance"


@admin.register(CustomerLedgerEntry)
class CustomerLedgerEntryAdmin(admin.ModelAdmin):
    list_display = ["ledger", "entry_type", "reference_number", "entry_date", "debit_amount", "credit_amount"]
    list_filter = ["entry_type", "entry_date"]
    search_fields = ["reference_number", "ledger__customer__name"]
    raw_id_fields = ["ledger"]
