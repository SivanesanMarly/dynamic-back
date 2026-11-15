from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Supplier, SupplierLedger

@receiver(post_save, sender=Supplier)
def create_supplier_ledger(sender, instance, created, **kwargs):
    if created:
        SupplierLedger.objects.create(
            supplier=instance,
            created_by=instance.created_by
        )