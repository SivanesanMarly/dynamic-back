from django.core.management.base import BaseCommand
from django.db.models import Count, Min
from apps.suppliers.models import SupplierLedgerEntry


class Command(BaseCommand):
    help = "Remove duplicate SupplierLedgerEntry rows created by the serializer+model double-write bug"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be deleted without actually deleting",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        # Find groups with more than one entry for the same (ledger, entry_type, reference_id)
        duplicates = (
            SupplierLedgerEntry.objects.values("ledger", "entry_type", "reference_id")
            .annotate(count=Count("id"), keep_id=Min("id"))
            .filter(count__gt=1, reference_id__isnull=False)
        )

        total_deleted = 0
        for group in duplicates:
            to_delete = SupplierLedgerEntry.objects.filter(
                ledger=group["ledger"],
                entry_type=group["entry_type"],
                reference_id=group["reference_id"],
            ).exclude(id=group["keep_id"])

            count = to_delete.count()
            if dry_run:
                self.stdout.write(
                    f"  Would delete {count} duplicate(s): ledger={group['ledger']} "
                    f"type={group['entry_type']} ref={group['reference_id']} (keeping id={group['keep_id']})"
                )
            else:
                to_delete.delete()
                self.stdout.write(
                    f"  Deleted {count} duplicate(s): ledger={group['ledger']} "
                    f"type={group['entry_type']} ref={group['reference_id']}"
                )
            total_deleted += count

        if total_deleted == 0:
            self.stdout.write(self.style.SUCCESS("No duplicate ledger entries found."))
        elif dry_run:
            self.stdout.write(self.style.WARNING(f"Dry run: would delete {total_deleted} duplicate entries."))
        else:
            self.stdout.write(self.style.SUCCESS(f"Done. Deleted {total_deleted} duplicate ledger entries."))
