from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db.models import Sum
from apps.purchases.models import PurchaseInvoice

class Command(BaseCommand):
    help = "Backfill paid_amount_cached and payment_status for all PurchaseInvoices"

    def handle(self, *args, **kwargs):
        invoices = PurchaseInvoice.objects.all()
        total = invoices.count()
        self.stdout.write(f"Processing {total} invoices...")

        for invoice in invoices.iterator():  # use iterator for large datasets
            total_paid = invoice.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
            invoice.paid_amount_cached = total_paid

            if total_paid >= invoice.grand_total:
                invoice.payment_status = "paid"
            elif total_paid > 0:
                invoice.payment_status = "partially_paid"
            else:
                invoice.payment_status = "unpaid"

            invoice.save(update_fields=["paid_amount_cached", "payment_status"])

        self.stdout.write(self.style.SUCCESS(f"Backfilled {total} invoices successfully."))