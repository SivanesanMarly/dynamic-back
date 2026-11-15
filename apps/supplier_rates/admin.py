from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import SupplierRateMaster, SupplierRateTier


class SupplierRateTierInline(admin.TabularInline):
    model = SupplierRateTier
    extra = 0
    fields = ["uom", "from_qty", "to_qty", "rate"]
    raw_id_fields = ["uom"]


@admin.register(SupplierRateMaster)
class SupplierRateMasterAdmin(CompanyAwareAdmin):
    list_display = ["supplier", "product", "effective_date", "expiry_date", "is_deleted"]
    list_filter = ["is_deleted", "effective_date"]
    search_fields = ["supplier__name", "product__name", "product__product_code"]
    raw_id_fields = ["supplier", "product"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    inlines = [SupplierRateTierInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = SupplierRateMaster.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
