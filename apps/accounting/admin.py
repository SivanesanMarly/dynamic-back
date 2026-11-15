from django.contrib import admin
from apps.core.admin import force_delete_selected, soft_delete_selected, restore_selected
from .models import Tax, FinancialYear


@admin.register(Tax)
class TaxAdmin(admin.ModelAdmin):
    list_display = ("name", "tax_type", "rate", "is_compound", "active", "is_deleted")
    search_fields = ("name",)
    list_filter = ("tax_type", "active", "is_deleted")
    ordering = ("name",)
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        return Tax.all_objects.all()


@admin.register(FinancialYear)
class FinancialYearAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "start_date", "end_date", "is_current", "is_closed", "is_deleted")
    search_fields = ("name", "company__name")
    list_filter = ("is_current", "is_closed", "is_deleted")
    ordering = ("-start_date",)
    readonly_fields = ["company", "is_current", "is_closed", "closed_at", "closed_by", "created_at", "updated_at", "deleted_at"]
    fields = [
        "company", "name", "start_date", "end_date",
        "is_current", "is_closed", "closed_at", "closed_by",
        "created_at", "updated_at", "deleted_at",
    ]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        return FinancialYear.all_objects.all()
