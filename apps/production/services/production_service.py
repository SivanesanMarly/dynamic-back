from django.db import transaction

from apps.inventory.models import Stock, StockLedgerEntry
from apps.production.models import ProductionEntry


class ProductionService:
    """
    Service layer for ProductionEntry business logic.
    Extend as needed for stock movements on entry completion.
    """

    @staticmethod
    @transaction.atomic
    def complete_production(
        production_entry,
        fg_warehouse,
        produced_qty,
        uom,
        user
    ):
        if production_entry.status != "in_progress":
            raise Exception("Production entry is not in progress")

        finished_product = production_entry.product
        company = production_entry.company

        finished_stock, _ = Stock.objects.get_or_create(
            company=company,
            warehouse=fg_warehouse,
            product=finished_product,
            uom=uom,
            defaults={"quantity": 0}
        )

        finished_stock.quantity += produced_qty
        finished_stock.save()

        StockLedgerEntry.objects.create(
            company=company,
            warehouse=fg_warehouse,
            product=finished_product,
            quantity_in=produced_qty,
            quantity_out=0,
            uom=uom,
            reference=production_entry.entry_number,
            remarks="Finished goods inward from production",
            created_by=user
        )

        production_entry.status = "completed"
        production_entry.save()

        return finished_stock
