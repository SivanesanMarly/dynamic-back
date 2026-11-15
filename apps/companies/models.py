from django.db import models
from django.conf import settings
from django.utils import timezone

class Company(models.Model):
    name = models.CharField(max_length=150, unique=True)
    company_prefix = models.CharField(max_length=10, unique=True, blank=True, null=True)
    gst_no = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email_purchase_order    = models.EmailField(blank=True, help_text='CC email for Purchase Order documents')
    email_proforma_invoice  = models.EmailField(blank=True, help_text='CC email for Proforma Invoice documents')
    email_sales_invoice     = models.EmailField(blank=True, help_text='CC email for Sales Invoice documents')
    email_delivery          = models.EmailField(blank=True, help_text='CC email for Delivery Order documents')
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)

    # Soft delete
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="companies_deleted_by"
    )

    # Audit fields
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="companies_created_by"
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="companies_updated_by"
    )

    class Meta:
        db_table = "companies"
        ordering = ["name"]
        indexes = [
            models.Index(fields=["is_deleted"]),
            models.Index(fields=["is_active"]),
            models.Index(fields=["name"]),
        ]

    def __str__(self):
        return self.name

    # Soft delete methods
    def soft_delete(self, user=None):
        self.is_deleted = True
        self.is_active = False
        self.deleted_at = timezone.now()
        if user:
            self.deleted_by = user
        self.save(update_fields=["is_deleted", "is_active", "deleted_at", "deleted_by"])

    def restore(self):
        self.is_deleted = False
        self.is_active = True
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=["is_deleted", "is_active", "deleted_at", "deleted_by"])

    def delete(self, using=None, keep_parents=False):
        self.soft_delete()

    def get_default_billing_address(self):
        return self.addresses.filter(type='billing', is_default=True).first()

    def get_default_delivery_address(self):
        return self.addresses.filter(type='delivery', is_default=True).first()

    def get_billing_addresses(self):
        return self.addresses.filter(type='billing')

    def get_delivery_addresses(self):
        return self.addresses.filter(type='delivery')


class Address(models.Model):
    ADDRESS_TYPES = (
        ('billing', 'Billing'),
        ('delivery', 'Delivery'),
    )

    company = models.ForeignKey(Company, related_name='addresses', on_delete=models.CASCADE)
    name = models.CharField(max_length=150, blank=True, null=True)
    type = models.CharField(max_length=10, choices=ADDRESS_TYPES)
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True, null=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    postal_code = models.CharField(max_length=18)
    country = models.CharField(max_length=100)
    gst_no = models.CharField(max_length=20, blank=True, null=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "company_addresses"
        # unique_together = ('company', 'type')  # only one billing & one delivery per company

    def __str__(self):
        return f"{self.company.name} - {self.type.capitalize()}"