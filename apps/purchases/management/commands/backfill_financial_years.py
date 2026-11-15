"""
Assign financial_year FK to existing transactions across all modules based on their date.

Usage:
    python manage.py backfill_financial_years
    python manage.py backfill_financial_years --dry-run
    python manage.py backfill_financial_years --batch-size=500

Safe to re-run — only processes records where financial_year is NULL.
"""
from django.core.management.base import BaseCommand

from apps.accounting.services import get_financial_year_for_date
from apps.purchases.models import (
    PurchaseOrder,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseReturn,
    DebitNote,
    PurchasePayment,
)
from apps.delivery.models import CustomerDeliveryChallan, JobWorkChallan, JobWorkReceipt
from apps.sales.models import SalesInvoice, SalesOrder
from apps.production.models import ProductionEntry
from apps.inventory.models import StockTransfer, StockOpening, GRNEntry

MODELS = [
    # Purchases
    (PurchaseOrder,           "order_date",      "company"),
    (GoodsReceiptNote,        "received_date",   "company"),
    (PurchaseInvoice,         "invoice_date",    "company"),
    (PurchaseReturn,          "return_date",     "company"),
    (DebitNote,               "date",            "company"),
    # Delivery
    (CustomerDeliveryChallan, "dc_date",         "company"),
    (JobWorkChallan,          "dc_date",         "company"),
    (JobWorkReceipt,          "receipt_date",    "company"),
    # Sales
    (SalesInvoice,            "invoice_date",    "company"),
    (SalesOrder,              "order_date",      "company"),
    # Production
    (ProductionEntry,         "production_date", "company"),
    # Inventory
    (StockTransfer,           "transfer_date",   "company"),
    (StockOpening,            "as_of_date",      "company"),
    (GRNEntry,                "entry_date",      "company"),
]


class Command(BaseCommand):
    help = "Backfill financial_year FK on all transaction models across all modules"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Preview without writing")
        parser.add_argument("--batch-size", type=int, default=200)

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        batch_size = options["batch_size"]

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN - no changes will be saved"))

        for Model, date_field, company_field in MODELS:
            self._process(Model, date_field, company_field, batch_size, dry_run)

        self._process_payments(batch_size, dry_run)

        self.stdout.write(self.style.SUCCESS("Done."))

    def _process(self, Model, date_field, company_field, batch_size, dry_run):
        manager = getattr(Model, "all_objects", Model.objects)
        qs = manager.filter(financial_year__isnull=True)
        total = qs.count()
        self.stdout.write(f"{Model.__name__}: {total} records without FY")

        to_update = []
        for obj in qs.iterator(chunk_size=batch_size):
            tx_date = getattr(obj, date_field, None)
            company = getattr(obj, company_field, None)
            if not tx_date or not company:
                continue
            fy = get_financial_year_for_date(company, tx_date)
            if fy:
                obj.financial_year = fy
                to_update.append(obj)

        if not dry_run and to_update:
            manager.bulk_update(to_update, ["financial_year"])

        self.stdout.write(f"  -> {len(to_update)}/{total} assigned FY")

    def _process_payments(self, batch_size, dry_run):
        qs = PurchasePayment.objects.filter(financial_year__isnull=True).select_related(
            "invoice__company"
        )
        total = qs.count()
        self.stdout.write(f"PurchasePayment: {total} records without FY")

        to_update = []
        for obj in qs.iterator(chunk_size=batch_size):
            tx_date = obj.payment_date
            company = None
            if obj.invoice:
                company = getattr(obj.invoice, "company", None)
            if not tx_date or not company:
                continue
            fy = get_financial_year_for_date(company, tx_date)
            if fy:
                obj.financial_year = fy
                to_update.append(obj)

        if not dry_run and to_update:
            PurchasePayment.objects.bulk_update(to_update, ["financial_year"])

        self.stdout.write(f"  -> {len(to_update)}/{total} assigned FY")
