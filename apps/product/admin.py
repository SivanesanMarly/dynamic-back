from django.contrib import admin
from .models import ProductImage, UnitOfMeasure, ProductCategory, Product, ProductBatch
from apps.core.admin import CompanyAwareAdmin, force_delete_selected, soft_delete_selected, restore_selected
from django.utils.safestring import mark_safe


@admin.register(UnitOfMeasure)
class UnitOfMeasureAdmin(CompanyAwareAdmin):
    list_display = ("code", "name", "is_weight_based", "is_deleted")
    search_fields = ("code", "name")
    list_filter = ("is_weight_based", "is_deleted")
    readonly_fields = ["created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = UnitOfMeasure.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(ProductCategory)
class ProductCategoryAdmin(CompanyAwareAdmin):
    list_display = ("name", "parent", "prefix", "is_deleted")
    search_fields = ("name",)
    list_filter = ("parent", "is_deleted")
    readonly_fields = ["created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = ProductCategory.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(ProductImage)
class ProductImageAdmin(CompanyAwareAdmin):
    list_display = ("id", "product", "preview", "caption", "image_size", "uploaded_at")
    readonly_fields = ("preview", "thumbnail_preview", "image_size", "uploaded_at")

    def preview(self, obj):
        if obj.image:
            return mark_safe(f'<img src="{obj.image.url}" width="80" style="object-fit:cover;" />')
        return "-"
    preview.short_description = "Image"

    def thumbnail_preview(self, obj):
        if obj.thumbnail:
            return mark_safe(f'<img src="{obj.thumbnail.url}" width="60" height="60" style="object-fit:cover;" />')
        return "-"
    thumbnail_preview.short_description = "Thumbnail"


@admin.register(Product)
class ProductAdmin(CompanyAwareAdmin):
    list_display = ("product_code", "name", "category", "product_type", "base_uom", "is_stock_item", "is_deleted")
    search_fields = ("product_code", "name", "composition", "quality", "shade")
    list_filter = ("product_type", "category", "is_stock_item", "is_deleted")
    readonly_fields = ["created_at", "updated_at", "deleted_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = Product.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs


@admin.register(ProductBatch)
class ProductBatchAdmin(CompanyAwareAdmin):
    list_display = ("product", "batch_number", "manufacturing_date", "expiry_date", "is_deleted")
    search_fields = ("batch_number", "product__name", "product__product_code")
    list_filter = ("manufacturing_date", "expiry_date", "product__category", "is_deleted")
    readonly_fields = ["created_at", "updated_at"]
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = ProductBatch.all_objects.all()
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs
