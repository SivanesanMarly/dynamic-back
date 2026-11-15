from django.db import models
from django.db.models import Q, Sum
from apps.core.models import BaseModel, CompanyAwareModel


class Customer(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("blocked", "Blocked"),
    )

    # Identity
    customer_code = models.CharField(max_length=30, unique=True, db_index=True)
    name = models.CharField(max_length=255, db_index=True)
    legal_name = models.CharField(max_length=255, blank=True)

    # Contact Information
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20)
    website = models.URLField(blank=True)

    # Tax & Compliance
    is_tax_registered = models.BooleanField(default=False)
    tax_number = models.CharField(max_length=50, blank=True, db_index=True)

    # Business Rules (accounts receivable)
    credit_limit = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    payment_terms_days = models.PositiveIntegerField(default=30)

    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")

    # Notes
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "customers"
        ordering = ["name"]
        indexes = [
            models.Index(fields=["customer_code"]),
            models.Index(fields=["name"]),
            models.Index(fields=["tax_number"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.customer_code} - {self.name}"

    def full_address(self):
        address = self.addresses.filter(address_type="billing", is_default=True).first()
        if not address:
            return ""
        parts = [
            address.address_line1,
            address.address_line2,
            address.city,
            address.state,
            address.country,
            address.postal_code,
        ]
        return ", ".join([part for part in parts if part])


class CustomerContact(models.Model):
    customer = models.ForeignKey(Customer, related_name="contacts", on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    designation = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20)
    is_primary = models.BooleanField(default=False)

    class Meta:
        db_table = "customer_contacts"
        ordering = ["-is_primary", "name"]
        indexes = [
            models.Index(fields=["customer"]),
            models.Index(fields=["is_primary"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.customer.name})"


class CustomerAddress(models.Model):
    ADDRESS_TYPE = (
        ("billing", "Billing"),
        ("shipping", "Shipping"),
    )

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="addresses")
    address_type = models.CharField(max_length=20, choices=ADDRESS_TYPE)
    name = models.CharField(max_length=255)
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    country = models.CharField(max_length=100)
    postal_code = models.CharField(max_length=20)
    gst_no = models.CharField(max_length=20, blank=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "customer_addresses"
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "address_type"],
                condition=Q(is_default=True),
                name="unique_customer_default_address_per_type"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.address_type})"

    def save(self, *args, **kwargs):
        if self.is_default:
            CustomerAddress.objects.filter(
                customer=self.customer,
                address_type=self.address_type,
                is_default=True
            ).update(is_default=False)
        super().save(*args, **kwargs)


class CustomerLedger(models.Model):
    customer = models.OneToOneField(Customer, related_name="ledger", on_delete=models.CASCADE)
    opening_balance = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "customer_ledgers"

    def __str__(self):
        return f"Ledger - {self.customer.name}"

    @property
    def current_balance(self):
        """
        AR balance: opening + credits (invoices/debit notes) - debits (payments/credit notes)
        """
        totals = self.entries.aggregate(credit=Sum("credit_amount"), debit=Sum("debit_amount"))
        return (
            self.opening_balance
            + (totals["credit"] or 0)
            - (totals["debit"] or 0)
        )


class CustomerLedgerEntry(models.Model):
    ENTRY_TYPE_CHOICES = (
        ("invoice",     "Sales Invoice"),
        ("payment",     "Payment Received"),
        ("credit_note", "Credit Note"),
        ("debit_note",  "Debit Note"),
        ("opening",     "Opening Balance"),
    )

    ledger = models.ForeignKey(CustomerLedger, related_name="entries", on_delete=models.CASCADE)
    entry_type = models.CharField(max_length=20, choices=ENTRY_TYPE_CHOICES)
    reference_id = models.PositiveIntegerField(null=True, blank=True)
    reference_number = models.CharField(max_length=100, blank=True)
    entry_date = models.DateField(default=models.functions.Now)
    description = models.CharField(max_length=255, blank=True)
    debit_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    credit_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        db_table = "customer_ledger_entries"
        ordering = ["entry_date", "id"]
        indexes = [
            models.Index(fields=["entry_type"]),
            models.Index(fields=["entry_date"]),
        ]

    def __str__(self):
        return f"{self.entry_type} - {self.reference_number}"
