from rest_framework import serializers
from decimal import Decimal

from apps.purchases.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    GoodsReceiptNoteItem,
    PurchaseInvoiceItem,
)

class PO_GRN_Invoice_ItemReportSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    uom = serializers.CharField()

    ordered_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    received_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    invoiced_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)

    pending_receipt = serializers.DecimalField(max_digits=15, decimal_places=2)
    pending_invoice = serializers.DecimalField(max_digits=15, decimal_places=2)

    status = serializers.CharField()


class PO_GRN_Invoice_ReportSerializer(serializers.Serializer):
    purchase_order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    supplier_name = serializers.CharField()
    order_date = serializers.DateField()

    items = PO_GRN_Invoice_ItemReportSerializer(many=True)

class SupplierOutstandingSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField()
    supplier_name = serializers.CharField()
    debit_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    credit_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    debit_note_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    outstanding = serializers.DecimalField(max_digits=15, decimal_places=2)

class StockReceivedInvoicedSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    warehouse = serializers.CharField()
    received_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    invoiced_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    pending_invoice = serializers.DecimalField(max_digits=15, decimal_places=2)

class ProcurementReconciliationSerializer(serializers.Serializer):
    po_number = serializers.CharField()
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    uom = serializers.CharField()

    ordered_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    received_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)
    invoiced_quantity = serializers.DecimalField(max_digits=15, decimal_places=2)

    pending_grn = serializers.DecimalField(max_digits=15, decimal_places=2)
    pending_invoice = serializers.DecimalField(max_digits=15, decimal_places=2)

# Aging Report (30/60/90 days)
class AgingReportSerializer(serializers.Serializer):
    invoice_number = serializers.CharField()
    supplier_name = serializers.CharField()
    invoice_date = serializers.DateField()
    due_days = serializers.IntegerField()
    outstanding_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    aging_bucket = serializers.CharField()

class CombinedInvoiceSerializer(serializers.Serializer):
    invoice_number = serializers.CharField()
    invoice_date = serializers.DateField()
    due_date = serializers.DateField()
    outstanding_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    aging_bucket = serializers.CharField()

class CombinedSupplierAgingSerializer(serializers.Serializer):
    supplier_name = serializers.CharField()
    total_outstanding = serializers.DecimalField(max_digits=15, decimal_places=2)
    _0_30_days = serializers.DecimalField(max_digits=15, decimal_places=2, source='0-30 days')
    _31_60_days = serializers.DecimalField(max_digits=15, decimal_places=2, source='31-60 days')
    _61_90_days = serializers.DecimalField(max_digits=15, decimal_places=2, source='61-90 days')
    _90_plus_days = serializers.DecimalField(max_digits=15, decimal_places=2, source='90+ days')
    invoices = CombinedInvoiceSerializer(many=True)

class DueBillsReportSerializer(serializers.Serializer):
    supplier_name = serializers.CharField()
    supplier_invoice_number = serializers.CharField()
    supplier_invoice_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    due_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    due_date = serializers.DateField()
    company_po_number = serializers.CharField(allow_null=True)
    email = serializers.EmailField()


class PurchaseReturnReportSerializer(serializers.Serializer):
    return_number = serializers.CharField()
    supplier_name = serializers.CharField()
    grn_number = serializers.CharField(allow_blank=True)
    invoice_number = serializers.CharField(allow_blank=True)
    return_date = serializers.DateField()
    status = serializers.CharField()
    reason = serializers.CharField(allow_blank=True)
    total_items = serializers.IntegerField()
    total_quantity = serializers.DecimalField(max_digits=15, decimal_places=3)
    total_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    confirmed_by = serializers.CharField(allow_blank=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)


class DebitNoteReportSerializer(serializers.Serializer):
    debit_note_number = serializers.CharField()
    supplier_name = serializers.CharField()
    purchase_return_number = serializers.CharField(allow_blank=True)
    invoice_number = serializers.CharField(allow_blank=True)
    date = serializers.DateField()
    status = serializers.CharField()
    reason = serializers.CharField(allow_blank=True)
    total_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    tax_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    grand_total = serializers.DecimalField(max_digits=15, decimal_places=2)
    approved_by = serializers.CharField(allow_blank=True)
    approved_at = serializers.DateTimeField(allow_null=True)