import django_filters

from apps.bom.models import BOM, ItemAttribute, ItemAttributeValue, ItemVariant


class ItemAttributeFilter(django_filters.FilterSet):
    name = django_filters.CharFilter(lookup_expr="icontains")
    code = django_filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = ItemAttribute
        fields = ["name", "code", "is_active"]


class ItemAttributeValueFilter(django_filters.FilterSet):
    attribute = django_filters.NumberFilter(field_name="attribute__id")
    attribute_code = django_filters.CharFilter(
        field_name="attribute__code", lookup_expr="iexact"
    )
    value = django_filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = ItemAttributeValue
        fields = ["attribute", "attribute_code", "value", "is_active"]


class ItemVariantFilter(django_filters.FilterSet):
    product = django_filters.NumberFilter(field_name="product__id")
    product_code = django_filters.CharFilter(
        field_name="product__product_code", lookup_expr="icontains"
    )
    variant_name = django_filters.CharFilter(lookup_expr="icontains")
    variant_code = django_filters.CharFilter(lookup_expr="icontains")
    # Filter by attribute value: ?attribute_value=5
    attribute_value = django_filters.NumberFilter(
        field_name="attribute_values__id"
    )
    # Filter by attribute code: ?attribute_code=COLOR
    attribute_code = django_filters.CharFilter(
        field_name="attribute_values__attribute__code", lookup_expr="iexact"
    )

    class Meta:
        model = ItemVariant
        fields = [
            "product", "product_code",
            "variant_name", "variant_code",
            "attribute_value", "attribute_code",
            "is_active",
        ]


class BOMFilter(django_filters.FilterSet):
    item = django_filters.NumberFilter(field_name="item__id")
    item_code = django_filters.CharFilter(
        field_name="item__product_code", lookup_expr="icontains"
    )
    item_name = django_filters.CharFilter(
        field_name="item__name", lookup_expr="icontains"
    )
    item_variant = django_filters.NumberFilter(field_name="item_variant__id")
    has_variant = django_filters.BooleanFilter(
        field_name="item_variant", lookup_expr="isnull", exclude=True
    )
    bom_code = django_filters.CharFilter(lookup_expr="icontains")
    version = django_filters.NumberFilter()

    class Meta:
        model = BOM
        fields = [
            "item", "item_code", "item_name",
            "item_variant", "has_variant",
            "bom_code", "version",
            "is_active",
        ]
