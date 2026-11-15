from django.db.models import Q
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from apps.accounting.services import auto_assign_financial_year
from apps.companies.views import CompanyScopedViewSet
from rest_framework.exceptions import PermissionDenied
from .models import ProductionEntry
from .serializers import ProductionEntrySerializer


class ProductionEntryViewSet(CompanyScopedViewSet):
    serializer_class = ProductionEntrySerializer
    permission_classes = [IsAuthenticated]
    queryset = ProductionEntry.all_objects.select_related(
        'product', 'uom', 'sales_order'
    ).prefetch_related('items__product', 'items__uom')

    def get_queryset(self):
        company = self.get_company()
        qs = ProductionEntry.objects.filter(company=company).select_related(
            'product', 'uom', 'sales_order'
        ).prefetch_related('items__product', 'items__uom')

        p = self.request.query_params

        if v := p.get('status'):
            qs = qs.filter(status=v)
        if v := p.get('product'):
            qs = qs.filter(product_id=v)
        if v := p.get('sales_order'):
            qs = qs.filter(sales_order_id=v)
        if v := p.get('from_date'):
            qs = qs.filter(production_date__gte=v)
        if v := p.get('to_date'):
            qs = qs.filter(production_date__lte=v)
        if v := p.get('search'):
            qs = qs.filter(
                Q(entry_number__icontains=v) |
                Q(product__name__icontains=v) |
                Q(product__product_code__icontains=v)
            )

        return qs.order_by('-production_date', '-id')

    def perform_create(self, serializer):
        company = self.get_company()
        instance = serializer.save(created_by=self.request.user)
        auto_assign_financial_year(instance, company)
        if instance.financial_year and instance.financial_year.is_closed:
            instance.soft_delete(user=self.request.user)
            raise PermissionDenied("Cannot create transactions in a closed financial year.")
        instance.save(update_fields=["financial_year"])

    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        original = self.get_object()
        items_data = list(original.items.values('product_id', 'quantity', 'uom_id', 'remarks'))
        original.pk = None
        original.entry_number = ''
        original.status = 'draft'
        original._state.adding = True
        original.save()
        for item_data in items_data:
            from .models import ProductionEntryItem
            ProductionEntryItem.objects.create(
                production_entry=original,
                product_id=item_data['product_id'],
                quantity=item_data['quantity'],
                uom_id=item_data['uom_id'],
                remarks=item_data['remarks'],
            )
        serializer = self.get_serializer(original)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='link-sales-order')
    def link_sales_order(self, request):
        entry_ids = request.data.get('entry_ids', [])
        sales_order_id = request.data.get('sales_order_id')
        if not entry_ids:
            return Response({'error': 'entry_ids required'}, status=status.HTTP_400_BAD_REQUEST)
        company = self.get_company()
        updated = ProductionEntry.objects.filter(
            id__in=entry_ids, company=company
        ).update(sales_order_id=sales_order_id)
        return Response({'updated': updated})
