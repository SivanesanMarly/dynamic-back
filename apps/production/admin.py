from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import ProductionEntry, ProductionEntryItem


class ProductionEntryItemInline(admin.TabularInline):
    model = ProductionEntryItem
    extra = 0
    fields = ["product", "uom", "quantity", "remarks"]
    raw_id_fields = ["product", "uom"]


@admin.register(ProductionEntry)
class ProductionEntryAdmin(CompanyAwareAdmin):
    list_display = ["entry_number", "product", "quantity", "uom", "production_date", "status", "is_deleted"]
    list_filter = ["status", "is_deleted", "production_date"]
    search_fields = ["entry_number", "product__name", "product__product_code"]
    raw_id_fields = ["product", "uom", "sales_order"]
    readonly_fields = ["entry_number", "created_at", "updated_at", "deleted_at"]
    inlines = [ProductionEntryItemInline]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = ProductionEntry.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
