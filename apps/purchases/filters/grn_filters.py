import django_filters
from apps.purchases.models import GoodsReceiptNote
from django.utils.dateparse import parse_date

class GoodsReceiptNoteFilter(django_filters.FilterSet):
    # Date filters
    from_date = django_filters.DateFilter(field_name="received_date", lookup_expr="gte")
    to_date = django_filters.DateFilter(field_name="received_date", lookup_expr="lte")

    # Text filters
    grn_number = django_filters.CharFilter(field_name="grn_number", lookup_expr="icontains")
    supplier_invoice_number = django_filters.CharFilter(field_name="supplier_invoice_number", lookup_expr="icontains")

    # Status filter — accepts a single value OR comma-separated values (e.g. "received,approved")
    status = django_filters.CharFilter(method="filter_status")
    supplier = django_filters.NumberFilter(field_name="supplier_id", lookup_expr="exact")
    warehouse = django_filters.NumberFilter(field_name="warehouse_id", lookup_expr="exact")
    purchase_order = django_filters.NumberFilter(field_name="purchase_order__order_number", lookup_expr="exact")

    # Filter by product in items (reverse relation)
    item = django_filters.NumberFilter(method="filter_by_item")
    financial_year = django_filters.NumberFilter(field_name="financial_year_id", lookup_expr="exact")

    class Meta:
        model = GoodsReceiptNote
        fields = [
            "status",
            "supplier",
            "warehouse",
            "purchase_order",
            "financial_year",
        ]

    def filter_status(self, queryset, name, value):
        statuses = [s.strip() for s in value.split(',') if s.strip()]
        return queryset.filter(status__in=statuses) if statuses else queryset

    def filter_by_item(self, queryset, name, value):
        return queryset.filter(items__product_id=value)