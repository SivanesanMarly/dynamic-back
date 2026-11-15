from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Customer, CustomerLedger


@receiver(post_save, sender=Customer)
def create_customer_ledger(sender, instance, created, **kwargs):
    if created:
        CustomerLedger.objects.get_or_create(
            customer=instance,
            defaults={"opening_balance": 0}
        )
