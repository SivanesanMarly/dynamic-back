from django.db.models import Sum, Count
from decimal import Decimal
from django.db.models import Q
from datetime import date, timedelta
from collections import defaultdict
from apps.purchases.models import (
    PurchaseInvoice,
    PurchaseOrder,
    GoodsReceiptNoteItem,
    PurchaseInvoiceItem,
    PurchaseOrderItem,
    PurchaseReturn,
    PurchaseReturnItem,
    DebitNote,
    DebitNoteItem,
)
from apps.inventory.models import StockLedgerEntry
from apps.purchases.services import get_invoice_outstanding
from apps.suppliers.models import Supplier, SupplierLedgerEntry

def get_po_grn_invoice_report(po: PurchaseOrder):
    report_items = []

    for po_item in po.items.all():
        ordered_qty = po_item.quantity

        received_qty = (
            GoodsReceiptNoteItem.objects.filter(
                grn__purchase_order=po,
                product=po_item.product,
                uom=po_item.uom,
                grn__status="received",
            ).aggregate(total=Sum("quantity_received"))["total"]
            or Decimal("0.00")
        )

        invoiced_qty = (
            PurchaseInvoiceItem.objects.filter(
                purchase_invoice__grn__purchase_order=po,
                product=po_item.product,
                uom=po_item.uom,
            ).aggregate(total=Sum("quantity"))["total"]
            or Decimal("0.00")
        )

        pending_receipt = ordered_qty - received_qty
        pending_invoice = received_qty - invoiced_qty

        if invoiced_qty >= ordered_qty:
            status = "completed"
        elif received_qty > 0 or invoiced_qty > 0:
            status = "partial"
        else:
            status = "pending"

        report_items.append({
            "product_id": po_item.product.id,
            "product_name": po_item.product.name,
            "uom": po_item.uom.name,
            "ordered_quantity": ordered_qty,
            "received_quantity": received_qty,
            "invoiced_quantity": invoiced_qty,
            "pending_receipt": pending_receipt,
            "pending_invoice": pending_invoice,
            "status": status,
        })

    return report_items

def get_supplier_outstanding_report(company=None):
    report = []
    suppliers = Supplier.objects.filter(company=company).order_by("name")
    for sup in suppliers:
        # Total Purchases: sum of non-cancelled invoices (direct from invoice model,
        # avoids dependency on ledger backfill for historical invoices)
        total_purchases = (
            PurchaseInvoice.objects.filter(supplier=sup, company=company)
            .exclude(status="cancelled")
            .aggregate(total=Sum("grand_total"))["total"] or Decimal("0.00")
        )

        entries = SupplierLedgerEntry.objects.filter(ledger__supplier=sup)
        # Payments: credit entries of type payment
        credit = (
            entries.filter(entry_type="payment")
            .aggregate(total=Sum("credit_amount"))["total"] or Decimal("0.00")
        )
        # Debit notes: tracked separately
        debit_note_total = (
            entries.filter(entry_type="debit_note")
            .aggregate(total=Sum("credit_amount"))["total"] or Decimal("0.00")
        )
        report.append({
            "supplier_id": sup.id,
            "supplier_name": sup.name,
            "debit_total": total_purchases,
            "credit_total": credit,
            "debit_note_total": debit_note_total,
            "outstanding": total_purchases - credit - debit_note_total,
        })
    return report

def get_stock_received_vs_invoiced_report():
    report = []
    # Group by product and warehouse
    entries = StockLedgerEntry.objects.filter(quantity_in__gt=0)
    for entry in entries:
        received_qty = entry.quantity_in
        invoiced_qty = PurchaseInvoiceItem.objects.filter(
            product=entry.product, uom=entry.uom
        ).aggregate(total=Sum("quantity"))["total"] or 0

        report.append({
            "product_id": entry.product.id,
            "product_name": entry.product.name,
            "warehouse": entry.warehouse.name,
            "received_quantity": received_qty,
            "invoiced_quantity": invoiced_qty,
            "pending_invoice": received_qty - invoiced_qty
        })
    return report

def get_procurement_reconciliation_report(filters=None, company=None):
    report = []

    po_items = PurchaseOrderItem.objects.select_related(
        "purchase_order", "product", "uom"
    ).filter(
        purchase_order__company=company   # ✅ IMPORTANT
    )

    # 🔹 APPLY FILTERS ON PO ITEMS
    if filters:
        if filters.get("purchase_order"):
            po_items = po_items.filter(
                purchase_order__order_number=filters.get("purchase_order")
            )

        if filters.get("item"):
            po_items = po_items.filter(product_id=filters.get("item"))

        if filters.get("supplier"):
            po_items = po_items.filter(
                purchase_order__supplier=filters.get("supplier")
            )

        if filters.get("from_date"):
            po_items = po_items.filter(
                purchase_order__order_date__gte=filters.get("from_date")
            )

        if filters.get("to_date"):
            po_items = po_items.filter(
                purchase_order__order_date__lte=filters.get("to_date")
            )

    for po_item in po_items:

        ordered_qty = po_item.quantity

        # 🔹 GRN FILTERING
        grn_qs = GoodsReceiptNoteItem.objects.filter(
            grn__purchase_order=po_item.purchase_order,
            product=po_item.product,
            uom=po_item.uom
        )

        if filters:
            if filters.get("grn"):
                grn_qs = grn_qs.filter(grn__grn_number=filters.get("grn"))

        received_qty = (
            grn_qs.aggregate(total=Sum("quantity_received"))["total"]
            or Decimal("0.00")
        )

        # 🔹 INVOICE FILTERING
        invoice_qs = PurchaseInvoiceItem.objects.filter(
            purchase_invoice__grn__purchase_order=po_item.purchase_order,
            product=po_item.product,
            uom=po_item.uom
        )

        if filters:
            if filters.get("status"):
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__status=filters.get("status")
                )

            if filters.get("payment_status"):
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__payment_status=filters.get("payment_status")
                )

            if filters.get("payment_approval_status"):
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__payment_approval_status=filters.get(
                        "payment_approval_status"
                    )
                )

            if filters.get("unpaid_or_partial") in ["true", "True", True]:
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__payment_status__in=["unpaid", "partially_paid"]
                )

            if filters.get("from_date"):
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__invoice_date__gte=filters.get("from_date")
                )

            if filters.get("to_date"):
                invoice_qs = invoice_qs.filter(
                    purchase_invoice__invoice_date__lte=filters.get("to_date")
                )

        invoiced_qty = (
            invoice_qs.aggregate(total=Sum("quantity"))["total"]
            or Decimal("0.00")
        )

        pending_grn = ordered_qty - received_qty
        pending_invoice = received_qty - invoiced_qty

        report.append({
            "po_number": po_item.purchase_order.order_number,
            "product_id": po_item.product.id,
            "product_name": po_item.product.name,
            "uom": po_item.uom.name,
            "ordered_quantity": ordered_qty,
            "received_quantity": received_qty,
            "invoiced_quantity": invoiced_qty,
            "pending_grn": pending_grn,
            "pending_invoice": pending_invoice
        })

    return report

def get_aging_report():
    report = []
    today = date.today()

    invoices = PurchaseInvoice.objects.select_related("supplier").filter(
        status__in=["verified", "approved"]
    )

    for inv in invoices:
        outstanding = inv.grand_total - inv.paid_amount_cached
        if outstanding <= 0:
            continue

        # Calculate due date based on supplier's payment terms (grace period)
        due_date = inv.invoice_date + timedelta(days=inv.supplier.payment_terms_days)

        # Days past due (0 if not yet due)
        due_days = (today - due_date).days
        due_days = max(due_days, 0)

        # Assign aging bucket
        if due_days <= 30:
            bucket = "0-30 days"
        elif due_days <= 60:
            bucket = "31-60 days"
        elif due_days <= 90:
            bucket = "61-90 days"
        else:
            bucket = "90+ days"

        report.append({
            "invoice_number": inv.invoice_number,
            "supplier_name": inv.supplier.name,
            "invoice_date": inv.invoice_date,
            "due_date": due_date,
            "due_days": due_days,
            "outstanding_amount": outstanding,
            "aging_bucket": bucket
        })

    return report

def get_combined_aging_report(company=None):
    today = date.today()

    # Define aging buckets
    buckets = ["0-30 days", "31-60 days", "61-90 days", "90+ days"]

    # Initialize supplier dictionary
    suppliers = defaultdict(lambda: {
        "buckets": {b: Decimal("0.00") for b in buckets},
        "total_outstanding": Decimal("0.00"),
        "invoices": []
    })

    invoices = PurchaseInvoice.objects.select_related("supplier").filter(
        company=company, status__in=["verified", "approved"]
    ).order_by("supplier__name")

    for inv in invoices:
        # Calculate outstanding
        outstanding = inv.grand_total - inv.paid_amount_cached
        if outstanding <= 0:
            continue  # skip fully paid invoices

        # Calculate due date based on supplier payment terms
        due_date = inv.invoice_date + timedelta(days=inv.supplier.payment_terms_days)
        due_days = max((today - due_date).days, 0)

        # Determine aging bucket
        if due_days <= 30:
            bucket = "0-30 days"
        elif due_days <= 60:
            bucket = "31-60 days"
        elif due_days <= 90:
            bucket = "61-90 days"
        else:
            bucket = "90+ days"

        # Update supplier summary
        suppliers[inv.supplier.name]["buckets"][bucket] += outstanding
        suppliers[inv.supplier.name]["total_outstanding"] += outstanding

        # Add invoice details
        suppliers[inv.supplier.name]["invoices"].append({
            "invoice_number": inv.invoice_number,
            "invoice_date": inv.invoice_date,
            "due_date": due_date,
            "outstanding_amount": outstanding,
            "aging_bucket": bucket
        })

    # Convert to list for serialization
    report = []
    for supplier_name, data in suppliers.items():
        report.append({
            "supplier_name": supplier_name,
            "total_outstanding": data["total_outstanding"],
            **data["buckets"],
            "invoices": data["invoices"]
        })

    return report

from datetime import date, timedelta
from collections import defaultdict
from decimal import Decimal

def get_due_bills_report(company=None, from_date=None, to_date=None, supplier_id=None, po_number=None, period=None):
    today = date.today()

    # Build query filters
    filters = Q(supplier_invoice_date__isnull=False)

    if supplier_id:
        filters &= Q(supplier__id=supplier_id)
    if po_number:
        filters &= Q(purchase_order__order_number=po_number)
    if from_date:
        filters &= Q(supplier_invoice_date__gte=from_date)
    if to_date:
        filters &= Q(supplier_invoice_date__lte=to_date)

    invoices = PurchaseInvoice.objects.select_related("supplier", "purchase_order").filter(
        company=company, status__in=["verified", "approved"]
    ).filter(filters)

    report = []

    for inv in invoices:
        due_date = inv.supplier_invoice_date + timedelta(days=inv.supplier.payment_terms_days)

        # Skip if due date is outside range
        if from_date and due_date < from_date:
            continue
        if to_date and due_date > to_date:
            continue

        # Determine period grouping if needed
        period_group = None
        if period == "weekly":
            period_group = due_date.isocalendar()[1]  # ISO week number
        elif period == "monthly":
            period_group = due_date.month

        report.append({
            "supplier_name": inv.supplier.name,
            "supplier_invoice_number": inv.supplier_invoice_number,
            "supplier_invoice_date": inv.supplier_invoice_date,
            "amount": inv.grand_total,
            "due_amount": inv.outstanding_amount,
            "due_date": due_date,
            "company_po_number": inv.purchase_order.order_number if inv.purchase_order else None,
            "email": inv.supplier.email,
            "period_group": period_group,  # Optional: for grouping in frontend
        })

    # Optional: sort by supplier name and due date
    report.sort(key=lambda x: (x["supplier_name"], x["due_date"]))

    return report


def get_purchase_return_report(filters=None, company=None):
    """Summary-level Purchase Return report with one row per return."""
    filters = filters or {}

    qs = PurchaseReturn.objects.select_related(
        "supplier", "grn", "invoice", "confirmed_by"
    ).annotate(
        item_count=Count("items"),
        qty_total=Sum("items__quantity"),
    )

    if company:
        qs = qs.filter(company=company)

    if filters.get("from_date"):
        qs = qs.filter(return_date__gte=filters["from_date"])
    if filters.get("to_date"):
        qs = qs.filter(return_date__lte=filters["to_date"])
    if filters.get("supplier"):
        qs = qs.filter(supplier_id=filters["supplier"])
    if filters.get("status"):
        qs = qs.filter(status=filters["status"])
    if filters.get("grn"):
        qs = qs.filter(grn__grn_number__icontains=filters["grn"])
    if filters.get("item"):
        qs = qs.filter(items__product_id=filters["item"]).distinct()
    if filters.get("search"):
        qs = qs.filter(return_number__icontains=filters["search"])

    report = []
    for pr in qs.order_by("-return_date", "-id"):
        report.append({
            "return_number": pr.return_number,
            "supplier_name": pr.supplier.name,
            "grn_number": pr.grn.grn_number if pr.grn else "",
            "invoice_number": pr.invoice.invoice_number if pr.invoice else "",
            "return_date": pr.return_date,
            "status": pr.status,
            "reason": pr.reason or "",
            "total_items": pr.item_count or 0,
            "total_quantity": pr.qty_total or Decimal("0.00"),
            "total_amount": pr.total_amount or Decimal("0.00"),
            "confirmed_by": pr.confirmed_by.get_full_name() if pr.confirmed_by else "",
            "confirmed_at": pr.confirmed_at,
        })
    return report


def get_debit_note_report(filters=None, company=None):
    """Summary-level Debit Note report with one row per debit note."""
    filters = filters or {}

    qs = DebitNote.objects.select_related(
        "supplier", "purchase_return", "invoice", "approved_by"
    )

    if company:
        qs = qs.filter(company=company)

    if filters.get("from_date"):
        qs = qs.filter(date__gte=filters["from_date"])
    if filters.get("to_date"):
        qs = qs.filter(date__lte=filters["to_date"])
    if filters.get("supplier"):
        qs = qs.filter(supplier_id=filters["supplier"])
    if filters.get("status"):
        qs = qs.filter(status=filters["status"])
    if filters.get("purchase_return"):
        qs = qs.filter(purchase_return__return_number__icontains=filters["purchase_return"])
    if filters.get("item"):
        qs = qs.filter(items__product_id=filters["item"]).distinct()
    if filters.get("search"):
        qs = qs.filter(debit_note_number__icontains=filters["search"])

    report = []
    for dn in qs.order_by("-date", "-id"):
        report.append({
            "debit_note_number": dn.debit_note_number,
            "supplier_name": dn.supplier.name,
            "purchase_return_number": dn.purchase_return.return_number if dn.purchase_return else "",
            "invoice_number": dn.invoice.invoice_number if dn.invoice else "",
            "date": dn.date,
            "status": dn.status,
            "reason": dn.reason or "",
            "total_amount": dn.total_amount or Decimal("0.00"),
            "tax_amount": dn.tax_amount or Decimal("0.00"),
            "grand_total": dn.grand_total or Decimal("0.00"),
            "approved_by": dn.approved_by.get_full_name() if dn.approved_by else "",
            "approved_at": dn.approved_at,
        })
    return report