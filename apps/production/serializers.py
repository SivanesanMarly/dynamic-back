from rest_framework import serializers
from django.db import transaction
from .models import ProductionEntry, ProductionEntryItem
from apps.product.models import Product, UnitOfMeasure

class ProductionEntryItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_code = serializers.CharField(source='product.product_code', read_only=True)
    uom_name = serializers.CharField(source='uom.name', read_only=True)

    class Meta:
        model = ProductionEntryItem
        fields = ['id', 'product', 'product_name', 'product_code', 'quantity', 'uom', 'uom_name', 'remarks']


class ProductionEntrySerializer(serializers.ModelSerializer):
    items = ProductionEntryItemSerializer(many=True, required=False, default=list)
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_code = serializers.CharField(source='product.product_code', read_only=True)
    uom_name = serializers.CharField(source='uom.name', read_only=True)
    sales_order_number = serializers.CharField(source='sales_order.order_number', read_only=True, default=None)
    sales_order_detail = serializers.SerializerMethodField()

    class Meta:
        model = ProductionEntry
        fields = [
            'id', 'entry_number', 'product', 'product_name', 'product_code',
            'quantity', 'uom', 'uom_name', 'production_date',
            'sales_order', 'sales_order_number', 'sales_order_detail',
            'status', 'remarks', 'items',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['entry_number', 'created_at', 'updated_at']

    def get_sales_order_detail(self, obj):
        if obj.sales_order_id:
            return {
                'id': obj.sales_order.id,
                'order_number': obj.sales_order.order_number,
                'status': obj.sales_order.status,
            }
        return None

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop('items', [])
        company = getattr(self.context.get('request'), 'company', None)
        entry = ProductionEntry.objects.create(**validated_data, company=company)
        for item_data in items_data:
            ProductionEntryItem.objects.create(production_entry=entry, **item_data)
        return entry

    @transaction.atomic
    def update(self, instance, validated_data):
        items_data = validated_data.pop('items', None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                ProductionEntryItem.objects.create(production_entry=instance, **item_data)
        return instance
