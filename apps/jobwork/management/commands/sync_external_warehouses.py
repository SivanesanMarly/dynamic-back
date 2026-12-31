"""
Interlink External Warehouses and Job Workers for every company, and optionally
clean up unlinked/duplicate dummy records.

Usage:
    python manage.py sync_external_warehouses
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.companies.models import Company
from apps.inventory.models import Warehouse
from apps.jobwork.models import JobWorker


class Command(BaseCommand):
    help = "Interlink External Warehouses with JobWorker masters and clean up duplicate dummy links."

    @transaction.atomic
    def handle(self, *args, **options):
        linked_count = 0
        created_count = 0

        for company in Company.objects.filter(is_active=True):
            ext_warehouses = Warehouse.objects.filter(
                company=company,
                warehouse_type=Warehouse.TYPE_EXTERNAL,
                is_active=True,
                is_deleted=False,
            ).order_by("id")

            for wh in ext_warehouses:
                worker = (
                    JobWorker.objects.filter(company=company, is_deleted=False, warehouse=wh)
                    .order_by("id")
                    .first()
                )
                if not worker:
                    worker = (
                        JobWorker.objects.filter(company=company, is_deleted=False, name__iexact=wh.name.strip())
                        .order_by("id")
                        .first()
                    )
                    if worker:
                        worker.warehouse = wh
                        if not worker.phone or worker.phone == "0000000000":
                            worker.phone = (wh.phone or "0000000000")[:20]
                        if not worker.address and (wh.address or wh.location):
                            worker.address = wh.address or wh.location
                        if not worker.contact_person and wh.contact_person:
                            worker.contact_person = wh.contact_person[:150]
                        worker.save(update_fields=["warehouse", "phone", "address", "contact_person", "updated_at"])
                        linked_count += 1
                    else:
                        JobWorker.objects.create(
                            company=company,
                            warehouse=wh,
                            name=wh.name.strip(),
                            contact_person=(wh.contact_person or "")[:150],
                            phone=(wh.phone or "0000000000")[:20],
                            address=wh.address or wh.location or "",
                            city=(wh.location or "")[:100],
                        )
                        created_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"External Warehouse ↔ Job Worker sync complete: {linked_count} linked, {created_count} created."
            )
        )
