"""
Remove all legacy 'External Warehouse' records (EXT-HUB, EXT-RET, WIP, or warehouse_type='external')
from active Job Work Orders and deactivate/soft-delete them.

Usage:
    python manage.py cleanup_external_warehouses
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.inventory.models import Warehouse
from apps.jobwork.models import JobWorker, JobWorkOrder


class Command(BaseCommand):
    help = "Detach and soft-delete legacy External Warehouses (EXT-HUB, EXT-RET, WIP, warehouse_type=external)."

    @transaction.atomic
    def handle(self, *args, **options):
        ext_qs = Warehouse.all_objects.filter(warehouse_type=Warehouse.TYPE_EXTERNAL)
        ext_ids = list(ext_qs.values_list("id", flat=True))

        orders_cleared = JobWorkOrder.all_objects.filter(warehouse_id__in=ext_ids).update(warehouse=None)
        workers_cleared = JobWorker.all_objects.filter(warehouse_id__in=ext_ids).update(warehouse=None)
        wh_deactivated = ext_qs.update(is_active=False, is_deleted=True)

        self.stdout.write(
            self.style.SUCCESS(
                f"External Warehouse cleanup complete: {wh_deactivated} external warehouse(s) removed, "
                f"{orders_cleared} order(s) detached, {workers_cleared} worker(s) detached."
            )
        )
