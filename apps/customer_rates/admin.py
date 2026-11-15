from django.contrib import admin
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from .models import CustomerRateMaster


@admin.register(CustomerRateMaster)
class CustomerRateMasterAdmin(CompanyAwareAdmin):
    list_display = ["customer", "product", "uom", "rate", "minimum_order_quantity", "effective_date", "expiry_date", "is_deleted"]
    list_filter = ["is_deleted", "effective_date"]
    search_fields = ["customer__name", "product__name", "product__product_code"]
    raw_id_fields = ["customer", "product", "uom"]
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = CustomerRateMaster.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
