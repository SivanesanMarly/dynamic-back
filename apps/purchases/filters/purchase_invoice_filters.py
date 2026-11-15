import django_filters
from apps.purchases.models import PurchaseInvoice

class PurchaseInvoiceFilter(django_filters.FilterSet):
    # 🔹 Date range filters
    from_date = django_filters.DateFilter(
        field_name="invoice_date", lookup_expr="gte"
    )
    to_date = django_filters.DateFilter(
        field_name="invoice_date", lookup_expr="lte"
    )

    # 🔹 Supplier filter
    supplier = django_filters.NumberFilter(
        field_name="supplier", lookup_expr="exact"
    )

    # 🔹 Purchase Order filter
    invoice_number = django_filters.CharFilter(
        field_name="invoice_number", lookup_expr="icontains"
    )

    # 🔹 Purchase Order filter
    purchase_order = django_filters.CharFilter(
        field_name="purchase_order__order_number", lookup_expr="icontains"
    )

    # 🔹 GRN filter
    grn = django_filters.CharFilter(
        field_name="grn__grn_number", lookup_expr="icontains"
    )

    # 🔹 Status filter
    status = django_filters.CharFilter(
        field_name="status", lookup_expr="exact"
    )

    # 🔹 Payment status (now DB field)
    payment_status = django_filters.CharFilter(
        field_name="payment_status", lookup_expr="exact"
    )

    # 🔹 Payment approval status
    payment_approval_status = django_filters.CharFilter(
        field_name="payment_approval_status", lookup_expr="exact"
    )

    # 🔹 Filter by item/product
    item = django_filters.NumberFilter(
        field_name="items__product", lookup_expr="exact"
    )

    # 🔹 Unpaid or partially paid filter
    unpaid_or_partial = django_filters.BooleanFilter(
        method="filter_unpaid_or_partial",
        label="Unpaid/Partial"
    )

    financial_year = django_filters.NumberFilter(field_name="financial_year_id", lookup_expr="exact")

    class Meta:
        model = PurchaseInvoice
        fields = [
            "supplier",
            "purchase_order",
            "grn",
            "status",
            "payment_status",
            "payment_approval_status",
            "unpaid_or_partial",
            "from_date",
            "to_date",
            "item",
            "financial_year",
        ]

    # ✅ Filter unpaid or partially paid using DB field
    def filter_unpaid_or_partial(self, queryset, name, value):
        if value:
            return queryset.filter(payment_status__in=["unpaid", "partially_paid"])
        return queryset