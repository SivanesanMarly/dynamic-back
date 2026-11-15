from django.contrib import admin
from .models import Company, Address
from apps.core.admin import force_delete_selected, soft_delete_selected, restore_selected


class AddressInline(admin.TabularInline):
    model = Address
    extra = 0
    fields = ["type", "name", "address_line1", "address_line2", "city", "state", "postal_code", "country", "is_default", "gst_no"]
    can_delete = True


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "is_active", "is_default", "is_deleted", "gst_no", "email", "phone", "created_at"]
    list_filter = ["is_active", "is_deleted", "is_default"]
    search_fields = ["name", "gst_no", "email"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    inlines = [AddressInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        # Show all companies including soft-deleted ones
        return Company._default_manager.all()


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = ["company", "type", "name", "city", "state", "country", "is_default"]
    list_filter = ["type", "is_default"]
    search_fields = ["company__name", "name", "city", "state"]
    raw_id_fields = ["company"]
