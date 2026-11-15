from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from decimal import Decimal
from django.db.models import Sum
# from apps.purchases.models import PurchaseOrder
from apps.suppliers.models import SupplierLedgerEntry



ALLOWED_STATUS_FLOW = {
    "draft": ["approved", "cancelled"],
    "approved": ["ordered", "cancelled"],
    "ordered": ["partially_received", "completed", "cancelled"],
    "partially_received": ["completed", "cancelled"],
    "received": [],
    "completed": [],
    "cancelled": []
}

def get_invoice_outstanding(invoice):
    supplier = invoice.supplier

    ledger_entries = SupplierLedgerEntry.objects.filter(
        ledger__supplier=supplier,
        entry_date__lte=invoice.invoice_date   # ✅ use entry_date
    ).order_by("entry_date", "id")

    balance = Decimal("0.00")

    for entry in ledger_entries:
        balance += entry.debit_amount
        balance -= entry.credit_amount

    return min(balance, invoice.grand_total)

def get_supplier_outstanding(supplier):
    totals = SupplierLedgerEntry.objects.filter(
        ledger__supplier=supplier     # ✅ FIX HERE
    ).aggregate(
        debit=Sum("debit_amount"),
        credit=Sum("credit_amount")
    )
    return (totals["debit"] or 0) - (totals["credit"] or 0)

@transaction.atomic
def change_po_status(*, po, new_status: str, user=None):
    """
    Change Purchase Order status safely with validation and audit support.

    Args:
        po (PurchaseOrder): Purchase order instance
        new_status (str): Target status
        user (User, optional): User performing the action

    Returns:
        PurchaseOrder: Updated purchase order

    Raises:
        ValidationError: If transition is invalid
    """

    current_status = po.status

    if current_status == new_status:
        return po

    allowed_next = ALLOWED_STATUS_FLOW.get(current_status, [])

    if new_status not in allowed_next:
        raise ValidationError(
            f"Invalid status transition: '{current_status}' → '{new_status}'"
        )

    # -----------------------------
    # Status-specific side effects
    # -----------------------------
    if new_status == "approved":
        po.approved_by = user
        po.approved_at = timezone.now()

    if new_status == "cancelled":
        po.cancelled_at = timezone.now()

    # -----------------------------
    # Update status
    # -----------------------------
    po.status = new_status
    update_fields = ["status", "updated_at"]
    if new_status == "approved":
        update_fields += ["approved_by", "approved_at"]
    if new_status == "cancelled":
        update_fields.append("cancelled_at")
    po.save(update_fields=update_fields)

    return po


@transaction.atomic
def create_invoice_from_po(
    *,
    po,
    invoice_date,
    user=None,
):
    from apps.purchases.models import PurchaseInvoice, PurchaseInvoiceItem

    if po.status != "received":
        raise ValidationError("Purchase Order must be received before invoicing")

    if PurchaseInvoice.objects.filter(purchase_order=po).exists():
        raise ValidationError("Invoice already exists for this Purchase Order")

    invoice = PurchaseInvoice.objects.create(
        supplier=po.supplier,
        purchase_order=po,
        invoice_date=invoice_date,
        created_by=user,
    )

    for item in po.items.all():
        PurchaseInvoiceItem.objects.create(
            purchase_invoice=invoice,
            product=item.product,
            quantity=item.quantity,
            uom=item.uom,
            rate=item.rate,
            created_by=user,
        )

    # ❌ NO posting here
    return invoice

@transaction.atomic
def post_purchase_invoice(*, invoice, user=None):
    from apps.inventory.models import Stock, Warehouse, StockLedgerEntry
    from apps.suppliers.models import SupplierLedger, SupplierLedgerEntry

    if getattr(invoice, "posted_at", None):
        raise ValidationError("Invoice already posted")

    default_warehouse, _ = Warehouse.objects.get_or_create(
        name="Raw Material Warehouse"
    )

    # 1️⃣ Stock
    for item in invoice.items.all():
        stock, _ = Stock.objects.get_or_create(
            product=item.product,
            warehouse=default_warehouse,
            uom=item.uom,
            defaults={"quantity": 0},
        )

        stock.quantity += item.quantity
        stock.save()

        StockLedgerEntry.objects.create(
            product=item.product,
            warehouse=default_warehouse,
            quantity_in=item.quantity,
            quantity_out=0,
            uom=item.uom,
            reference=f"Purchase Invoice #{invoice.invoice_number}",
            created_by=user,
        )

    # 2️⃣ Supplier ledger
    ledger, _ = SupplierLedger.objects.get_or_create(
        supplier=invoice.supplier
    )

    SupplierLedgerEntry.objects.create(
        ledger=ledger,
        entry_type="invoice",
        reference_id=invoice.id,
        reference_number=invoice.invoice_number,
        entry_date=invoice.invoice_date,
        description=f"Purchase Invoice {invoice.invoice_number}",
        debit_amount=invoice.grand_total,
        credit_amount=0,
    )

    # 3️⃣ Mark posted
    invoice.posted_at = timezone.now()
    invoice.save(update_fields=["posted_at"])

@transaction.atomic
def apply_payment_to_invoice(*, invoice, payment, amount):
    from .models import PurchasePayment
    if amount <= 0:
        raise ValidationError("Amount must be positive")

    if amount > invoice.outstanding_amount:
        raise ValidationError("Payment exceeds invoice outstanding")

    PurchasePayment.objects.create(
        invoice=invoice,
        payment=payment,
        amount=Decimal(amount)
    )

@transaction.atomic
def apply_payment_to_supplier(*, supplier, amount, payment_date, mode, reference=None):
    from apps.purchases.models import PurchasePayment
    from apps.suppliers.models import SupplierLedger, SupplierLedgerEntry

    outstanding = get_supplier_outstanding(supplier)

    if amount <= 0:
        raise ValidationError("Amount must be positive")

    if amount > outstanding:
        raise ValidationError("Payment exceeds supplier outstanding")

    payment = PurchasePayment.objects.create(
        supplier=supplier,
        payment_date=payment_date,
        payment_mode=mode,
        amount=amount,
        reference_number=reference,
    )

    ledger, _ = SupplierLedger.objects.get_or_create(supplier=supplier)

    SupplierLedgerEntry.objects.create(
        ledger=ledger,
        entry_type="payment",
        reference_id=payment.id,
        reference_number=reference or f"PAY-{payment.id}",
        entry_date=payment_date,
        description=f"Payment via {mode}",
        debit_amount=0,
        credit_amount=amount,
    )

    return payment


@transaction.atomic
def create_invoice_from_grn(grn, invoice_date, user=None):
    from apps.purchases.models import GoodsReceiptNote, PurchaseInvoice, PurchaseInvoiceItem
    if grn.status != "received":
        raise ValueError("GRN must be received before invoicing")

    if grn.is_fully_invoiced:
        raise ValueError("GRN already fully invoiced")

    # Create invoice header
    invoice = PurchaseInvoice.objects.create(
        supplier=grn.supplier,
        grn=grn,
        invoice_date=invoice_date,
        remarks=f"Invoice generated from GRN {grn.grn_number}",
        created_by=user,
    )

    total_amount = Decimal("0.00")

    # Create invoice items
    for grn_item in grn.items.all():
        remaining_qty = grn_item.remaining_invoice_quantity

        if remaining_qty <= 0:
            continue

        po_item = None
        if grn.purchase_order:
            po_item = grn.purchase_order.items.filter(
                product=grn_item.product,
                uom=grn_item.uom
            ).first()

        rate = po_item.rate if po_item else Decimal("0.00")
        amount = remaining_qty * rate

        PurchaseInvoiceItem.objects.create(
            purchase_invoice=invoice,
            product=grn_item.product,
            quantity=remaining_qty,
            uom=grn_item.uom,
            rate=rate,
            amount=amount,
        )

        total_amount += amount

    # Update totals
    invoice.total_amount = total_amount
    invoice.tax_amount = Decimal("0.00")
    invoice.grand_total = total_amount
    invoice.save(update_fields=["total_amount", "tax_amount", "grand_total"])

    return invoice