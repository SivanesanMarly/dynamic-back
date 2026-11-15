from datetime import date

_DATE_FIELD_MAP = {
    # Purchases
    "PurchaseOrder":           "order_date",
    "GoodsReceiptNote":        "received_date",
    "PurchaseInvoice":         "invoice_date",
    "PurchasePayment":         "payment_date",
    "PurchaseReturn":          "return_date",
    "DebitNote":               "date",
    # Delivery
    "CustomerDeliveryChallan": "dc_date",
    "JobWorkChallan":          "dc_date",
    "JobWorkReceipt":          "receipt_date",
    # Sales
    "SalesInvoice":            "invoice_date",
    "SalesOrder":              "order_date",
    "ProformaInvoice":         "pi_date",
    # Production
    "ProductionEntry":         "production_date",
    # Inventory
    "StockTransfer":           "transfer_date",
    "StockOpening":            "as_of_date",
    "GRNEntry":                "entry_date",
}


def get_financial_year_for_date(company, transaction_date: date):
    from apps.accounting.models import FinancialYear
    return (
        FinancialYear.objects
        .filter(
            company=company,
            start_date__lte=transaction_date,
            end_date__gte=transaction_date,
            is_closed=False,
            is_deleted=False,
        )
        .first()
    )


def auto_assign_financial_year(instance, company):
    date_field = _DATE_FIELD_MAP.get(type(instance).__name__)
    if not date_field:
        return
    tx_date = getattr(instance, date_field, None)
    if not tx_date:
        return
    instance.financial_year = get_financial_year_for_date(company, tx_date)
