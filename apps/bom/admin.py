from django.contrib import admin

from apps.bom.models import BOM, BOMItem, ItemAttribute, ItemAttributeValue, ItemVariant, ItemVariantValue


@admin.register(ItemAttribute)
class ItemAttributeAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "sort_order", "is_active"]
    search_fields = ["name", "code"]
    ordering = ["sort_order", "name"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_deleted=False)


class ItemAttributeValueInline(admin.TabularInline):
    model = ItemAttributeValue
    extra = 1
    fields = ["value", "code", "sort_order", "is_active"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_deleted=False)


@admin.register(ItemAttributeValue)
class ItemAttributeValueAdmin(admin.ModelAdmin):
    list_display = ["attribute", "value", "code", "sort_order", "is_active"]
    list_filter = ["attribute"]
    search_fields = ["value", "code", "attribute__name"]
    ordering = ["attribute__sort_order", "sort_order", "value"]
    autocomplete_fields = ["attribute"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_deleted=False).select_related("attribute")


class ItemVariantValueInline(admin.TabularInline):
    model = ItemVariantValue
    extra = 1
    fields = ["attribute_value"]
    autocomplete_fields = ["attribute_value"]


@admin.register(ItemVariant)
class ItemVariantAdmin(admin.ModelAdmin):
    list_display = ["product", "variant_name", "variant_code", "sort_order", "is_active"]
    list_filter = ["is_active", "product__product_type"]
    search_fields = ["variant_name", "variant_code", "product__name", "product__product_code"]
    readonly_fields = ["variant_name", "created_at", "updated_at"]
    autocomplete_fields = ["product"]
    inlines = [ItemVariantValueInline]

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .filter(is_deleted=False)
            .select_related("product")
            .prefetch_related("variant_values__attribute_value__attribute")
        )


class BOMItemInline(admin.TabularInline):
    model = BOMItem
    extra = 0
    fields = ["raw_material", "weight_grams", "remarks"]
    autocomplete_fields = ["raw_material"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_deleted=False).select_related("raw_material")


@admin.register(BOM)
class BOMAdmin(admin.ModelAdmin):
    list_display = [
        "bom_code", "item", "item_variant", "version",
        "total_weight_grams", "is_active", "created_at",
    ]
    list_filter = ["is_active", "item__product_type"]
    search_fields = ["bom_code", "item__name", "item__product_code"]
    readonly_fields = ["bom_code", "total_weight_grams", "created_at", "updated_at"]
    autocomplete_fields = ["item", "item_variant"]
    inlines = [BOMItemInline]

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .filter(is_deleted=False)
            .select_related("item", "item_variant")
        )
