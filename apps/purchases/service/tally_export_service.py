from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP
from openpyxl import Workbook
from apps.purchases.utils.tally_columns import TALLY_COLUMNS

def neg(value):
    try:
        return -float(value or 0)
    except (TypeError, ValueError):
        return 0

class ExcelBuilder:
    def __init__(self, sheet_name="Sheet1"):
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = sheet_name

    def add_row(self, row):
        self.ws.append(row)

    def fmt_qty(self, value):
        from decimal import Decimal, ROUND_HALF_UP

        if value is None:
            return "0.000"

        return str(
            Decimal(value).quantize(Decimal("0.000"), rounding=ROUND_HALF_UP)
        )

    @staticmethod
    def fmt_money(value):
        from decimal import Decimal, ROUND_HALF_UP

        if value is None:
            return "0.00"

        return str(
            Decimal(value).quantize(Decimal("0.00"), rounding=ROUND_HALF_UP)
        )

    def fmt(self, value):
        """
        Return raw numeric value (NO rounding)
        Excel will handle display formatting
        """
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return value

    def format_column_two_decimals(self, column_letters):
        """
        Apply Excel formatting (0.00) to columns
        """
        for col in column_letters:
            for cell in self.ws[col]:
                cell.number_format = '0.00'

    def save(self):
        from io import BytesIO
        output = BytesIO()
        self.wb.save(output)
        output.seek(0)
        return output

def export_purchase_tally_format(invoices):
    from django.db.models import QuerySet
    if isinstance(invoices, QuerySet):
        invoices = list(
            invoices
            .select_related("supplier", "purchase_order")
            .prefetch_related(
                "supplier__addresses",
                "items__product",
                "items__taxes",
                "charges__taxes",
            )
        )
    else:
        invoices = list(invoices)

    excel = ExcelBuilder(sheet_name="Purchase Export")

    excel.add_row(TALLY_COLUMNS)

    for invoice in invoices:
        supplier = invoice.supplier
        billing = next((a for a in supplier.addresses.all() if a.is_default), None)

        shipping_name = invoice.purchase_order.shipping_name if invoice.purchase_order else ""
        shipping_address_line1 = invoice.purchase_order.shipping_address_line1 if invoice.purchase_order else ""
        shipping_address_line2 = invoice.purchase_order.shipping_address_line2 if invoice.purchase_order else ""
        shipping_city = invoice.purchase_order.shipping_city if invoice.purchase_order else ""
        shipping_state = invoice.purchase_order.shipping_state if invoice.purchase_order else ""
        shipping_postal_code = invoice.purchase_order.shipping_postal_code if invoice.purchase_order else ""
        shipping_country = invoice.purchase_order.shipping_country if invoice.purchase_order else ""
        shipping_gst_no = invoice.purchase_order.shipping_gst_no if invoice.purchase_order else ""

        date = invoice.invoice_date.strftime("%d-%m-%Y")
        # Use supplier invoice number in Invoice No. and Narration columns.
        # Falls back to our own invoice_number if supplier hasn't provided one.
        supplier_inv_no = invoice.supplier_invoice_number or invoice.invoice_number


        # Build narration: "ItemName UOM Qty, ItemName UOM Qty"
        item_narrations = []

        for item in invoice.items.all():
            item_name = item.product.name
            uom = getattr(item, "uom", "") or ""
            qty = excel.fmt_qty(item.quantity)
            rate = excel.fmt_money(item.rate)

            item_narrations.append(f"({item_name} Qty:{qty}{uom} @ {rate})".strip())

        narration_text = ", ".join(item_narrations)

        # -----------------------------
        # 🟢 1. PARTY ROW (Supplier)
        # -----------------------------
        excel.add_row([
            date,
            "Purchase",
            invoice.invoice_number,
            supplier_inv_no,
            date,
            "",
            billing.city if billing else "",
            "",
            supplier.name,
            billing.address_line1 if billing else "",
            billing.address_line2 if billing else "",
            billing.city if billing else "",
            billing.state if billing else "",
            billing.country if billing else "",
            billing.postal_code if billing else "",
            billing.gst_no if billing else "",
            shipping_name,
            shipping_address_line1,
            shipping_address_line2,
            shipping_city,
            shipping_state,
            shipping_country,
            shipping_postal_code,
            shipping_gst_no,
            supplier.name, #22
            excel.fmt(invoice.grand_total),
            "",
            "",
            "",
            "",
            "Item Invoice",
            f"B.No. {supplier_inv_no}, {narration_text}",
            billing.state if billing else "",
            billing.city if billing else "",
            billing.city if billing else "",
            "",
        ])

        # -----------------------------
        # 🟡 2. ITEM ROWS
        # -----------------------------
        for item in invoice.items.all():
            ledger_name = (
                item.product.tally_ledger_name.strip()
                if item.product.tally_ledger_name and item.product.tally_ledger_name.strip()
                else "Purchase A/c"
            )
            excel.add_row([
                date,
                "Purchase",
                invoice.invoice_number,
                supplier_inv_no,
                date,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                ledger_name,
                excel.fmt(neg(item.amount)),
                item.product.name,
                excel.fmt(item.quantity),
                excel.fmt(item.rate),
                excel.fmt(item.amount),
                "", "", "", "", "", "",
            ])

        # -----------------------------
        # 🟠 3. OTHER CHARGES (Freight, Packing, Discount)
        # Tally sign convention:
        #   addition  (e.g. Transport) → negative  (increases cost, CR side)
        #   deduction (e.g. Discount)  → positive  (reduces cost, DR side)
        # This keeps the voucher balanced (all rows sum to zero).
        # -----------------------------
        for charge in invoice.charges.all():
            if charge.charge_type == "deduction":
                charge_ledger_amount = excel.fmt(float(charge.amount or 0))
            else:
                charge_ledger_amount = excel.fmt(neg(charge.amount))

            excel.add_row([
                date,
                "Purchase",
                invoice.invoice_number,
                supplier_inv_no,
                date,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                charge.name,
                charge_ledger_amount,
                "", "", "", "", "", "",
            ])

        # -----------------------------
        # 🔵 4. TAX ROWS
        # Compute each tax's amount independently from item amounts and rates
        # so different-rate taxes (e.g. CGST 9% vs CESS 1%) are correct.
        # All arithmetic uses Decimal + ROUND_HALF_UP to avoid float errors.
        # Signs: addition charge tax → negative (cost), deduction → positive.
        # -----------------------------
        tax_totals: dict[str, Decimal] = {}

        # 4a. From items — derive each tax amount from item.amount and tax.rate
        for item in invoice.items.all():
            item_taxes = list(item.taxes.all())
            if not item_taxes:
                continue
            base = Decimal(str(item.amount or 0))
            running = base
            for tax in item_taxes:
                rate = Decimal(str(tax.rate)) / Decimal("100")
                if tax.is_compound:
                    tax_amt = running * rate
                    running += tax_amt
                else:
                    tax_amt = base * rate
                tax_totals[tax.name] = tax_totals.get(tax.name, Decimal("0")) + tax_amt

        # 4b. From taxable charges — derive each tax amount from charge.amount and tax.rate
        for charge in invoice.charges.all():
            if not charge.taxable:
                continue
            charge_taxes = list(charge.taxes.all())
            if not charge_taxes:
                continue
            sign = Decimal("1") if charge.charge_type == "addition" else Decimal("-1")
            base = Decimal(str(charge.amount or 0))
            running = base
            for tax in charge_taxes:
                rate = Decimal(str(tax.rate)) / Decimal("100")
                if tax.is_compound:
                    tax_amt = running * rate
                    running += tax_amt
                else:
                    tax_amt = base * rate
                tax_totals[tax.name] = tax_totals.get(tax.name, Decimal("0")) + sign * tax_amt

        for tax_name, tax_amount in tax_totals.items():
            rounded_tax = tax_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            excel.add_row([
                date,
                "Purchase",
                invoice.invoice_number,
                supplier_inv_no,
                date,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                f"Input {tax_name}",
                excel.fmt(neg(rounded_tax)),
                "", "", "", "", "", "",
            ])

        # -----------------------------
        # 🟣 5. ROUND OFF
        # -----------------------------
        if invoice.round_off:
            excel.add_row([
                date,
                "Purchase",
                invoice.invoice_number,
                supplier_inv_no,
                date,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "Round Off",
                excel.fmt(neg(invoice.round_off)),
                "", "", "", "", "", "",
            ])

    # Apply formatting to amount columns (example: W, Z, AA columns)
    excel.format_column_two_decimals(["Y", "AB", "AC"])

    return excel.save()

def export_multiple_purchases_to_excel(invoices):
    wb = Workbook()
    ws = wb.active
    ws.title = "Purchase Export"

    # Header (SAME as sales)
    headers = [
        "Date", "Voucher Type", "Voucher No", "Party Ledger",
        "Sales Ledger", "Item", "Qty", "Rate", "Amount",
        "GST Ledger", "GST Amount"
    ]

    ws.append(headers)

    invoices = invoices.select_related("supplier").prefetch_related(
        "items__product",
        "items__taxes"
    )

    for invoice in invoices:
        for item in invoice.items.all():
            base_row = [
                invoice.invoice_date.strftime("%d-%m-%Y"),
                "Purchase",
                invoice.invoice_number,
                invoice.supplier.name,
                "Purchase A/c",
                item.product.name,
                float(item.quantity),
                float(item.rate),
                float(item.amount),
            ]

            if item.taxes.exists():
                for tax in item.taxes.all():
                    ws.append([
                        *base_row,
                        tax.name,
                        float(item.tax_amount),
                    ])
            else:
                ws.append([
                    *base_row,
                    "",
                    0,
                ])

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return output