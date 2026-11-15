from django.db import models
from django.db.models import Q
from apps.core.models import BaseModel,CompanyAwareModel    # adjust import path

class Supplier(CompanyAwareModel, BaseModel):
    """
    Master Supplier model for ERP / Purchase System
    """

    STATUS_CHOICES = (
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("blocked", "Blocked"),
    )

    # --------------------------------------------------
    # Identity
    # --------------------------------------------------
    supplier_code = models.CharField(
        max_length=30,
        unique=True,
        db_index=True
    )
    name = models.CharField(
        max_length=255,
        db_index=True
    )
    legal_name = models.CharField(
        max_length=255,
        blank=True
    )

    # --------------------------------------------------
    # Contact Information
    # --------------------------------------------------
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20)
    website = models.URLField(blank=True)

    # --------------------------------------------------
    # Tax & Compliance
    # --------------------------------------------------
    is_tax_registered = models.BooleanField(default=False)
    tax_number = models.CharField(
        max_length=50,
        blank=True,
        db_index=True
    )

    # --------------------------------------------------
    # Banking Information
    # --------------------------------------------------
    bank_name = models.CharField(max_length=255, blank=True)
    bank_account_number = models.CharField(max_length=50, blank=True)
    bank_ifsc_swift = models.CharField(max_length=50, blank=True)

    # --------------------------------------------------
    # Business Rules
    # --------------------------------------------------
    credit_limit = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )
    payment_terms_days = models.PositiveIntegerField(default=30)

    # --------------------------------------------------
    # Supplier Status
    # --------------------------------------------------
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="active"
    )

    # --------------------------------------------------
    # Notes
    # --------------------------------------------------
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "suppliers"
        ordering = ["name"]
        indexes = [
            models.Index(fields=["supplier_code"]),
            models.Index(fields=["name"]),
            models.Index(fields=["tax_number"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.supplier_code} - {self.name}"
    def is_active_supplier(self):
        return self.status == "active"
    def is_inactive_supplier(self):
        return self.status == "inactive"
    def is_blocked_supplier(self):
        return self.status == "blocked"
    def full_address(self):
        address = self.addresses.filter(
            address_type="billing",
            is_default=True
        ).first()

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

    def contact_info(self):
        return f"Email: {self.email}, Phone: {self.phone}, Website: {self.website}"
    def tax_info(self):
        if self.is_tax_registered:
            return f"Tax Registered: Yes, Tax Number: {self.tax_number}"
        return "Tax Registered: No"
    def banking_info(self):
        return f"Bank: {self.bank_name}, Account Number: {self.bank_account_number}, IFSC/SWIFT: {self.bank_ifsc_swift}"


class SupplierContact(models.Model):
    """
    Supplier contact persons
    """

    supplier = models.ForeignKey(
        Supplier,
        related_name="contacts",
        on_delete=models.CASCADE
    )

    name = models.CharField(max_length=255)
    designation = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20)

    is_primary = models.BooleanField(default=False)

    class Meta:
        db_table = "supplier_contacts"
        ordering = ["-is_primary", "name"]
        indexes = [
            models.Index(fields=["supplier"]),
            models.Index(fields=["is_primary"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.supplier.name})"
    def contact_details(self):
        return f"Email: {self.email}, Phone: {self.phone}"

class SupplierAddress(models.Model):
    ADDRESS_TYPE = (
        ("billing", "Billing"),
        ("shipping", "Shipping"),
    )

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        related_name="addresses"
    )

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
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "address_type"],
                condition=Q(is_default=True),
                name="unique_default_address_per_type"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.address_type})"

    def save(self, *args, **kwargs):
        if self.is_default:
            SupplierAddress.objects.filter(
                supplier=self.supplier,
                address_type=self.address_type,
                is_default=True
            ).update(is_default=False)

        super().save(*args, **kwargs)

class SupplierLedger(models.Model):
    """
    One ledger per supplier
    """

    supplier = models.OneToOneField(
        Supplier,
        related_name="ledger",
        on_delete=models.CASCADE
    )

    opening_balance = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    class Meta:
        db_table = "supplier_ledgers"

    def __str__(self):
        return f"Ledger - {self.supplier.name}"

    @property
    def current_balance(self):
        """
        Opening Balance
        + Credits
        - Debits
        """
        totals = self.entries.aggregate(
            credit=models.Sum("credit_amount"),
            debit=models.Sum("debit_amount")
        )
        return (
            self.opening_balance
            + (totals["credit"] or 0)
            - (totals["debit"] or 0)
        )

class SupplierLedgerEntry(models.Model):
    """
    Ledger entries (immutable accounting records)
    """

    ENTRY_TYPE_CHOICES = (
        ("invoice", "Purchase Invoice"),
        ("payment", "Payment"),
        ("credit_note", "Credit Note"),
        ("debit_note", "Debit Note"),
        ("opening", "Opening Balance"),
    )

    ledger = models.ForeignKey(
        SupplierLedger,
        related_name="entries",
        on_delete=models.CASCADE
    )

    entry_type = models.CharField(
        max_length=20,
        choices=ENTRY_TYPE_CHOICES
    )

    reference_id = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Invoice ID / Payment ID"
    )

    reference_number = models.CharField(
        max_length=100,
        blank=True
    )

    entry_date = models.DateField(default=models.functions.Now)

    description = models.CharField(max_length=255, blank=True)

    # Accounting
    debit_amount = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )
    credit_amount = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )


    class Meta:
        db_table = "supplier_ledger_entries"
        ordering = ["entry_date", "id"]
        indexes = [
            models.Index(fields=["entry_type"]),
            models.Index(fields=["entry_date"]),
        ]

    def __str__(self):
        return f"{self.entry_type} - {self.reference_number}"