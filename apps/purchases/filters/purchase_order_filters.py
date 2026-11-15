import django_filters
from django.db.models import F
from apps.purchases.models import PurchaseOrder


class PurchaseOrderFilter(django_filters.FilterSet):
    from_date = django_filters.DateFilter(
        field_name="order_date", lookup_expr="gte"
    )
    to_date = django_filters.DateFilter(
        field_name="order_date", lookup_expr="lte"
    )

    po_number = django_filters.CharFilter(
        field_name="order_number", lookup_expr="icontains"
    )

    supplier = django_filters.NumberFilter(method="filter_by_supplier")
    item = django_filters.NumberFilter(method="filter_by_item")
    has_pending_qty = django_filters.CharFilter(method="filter_has_pending_qty")
    financial_year = django_filters.NumberFilter(field_name="financial_year_id", lookup_expr="exact")

    class Meta:
        model = PurchaseOrder
        fields = ["status", "supplier", "financial_year"]

    def filter_by_item(self, queryset, name, value):
        return queryset.filter(items__product_id=value)

    def filter_by_supplier(self, queryset, name, value):
        return queryset.filter(supplier_id=value)

    def filter_has_pending_qty(self, queryset, name, value):
        if value and value.lower() in ("true", "1", "yes"):
            return queryset.filter(_total_ordered__gt=F("_total_received"))
        return queryset