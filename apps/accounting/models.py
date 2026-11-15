# accounting/models.py
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from decimal import Decimal
from apps.core.models import BaseModel, CompanyAwareModel


class Tax(BaseModel):
    TAX_TYPE_CHOICES = (
        ("igst", "IGST"),
        ("cgst", "CGST"),
        ("sgst", "SGST"),
        ("vat", "VAT"),
        ("cess", "CESS"),
        ("other", "Other"),
    )

    name = models.CharField(max_length=255)
    tax_type = models.CharField(max_length=50, choices=TAX_TYPE_CHOICES)
    rate = models.DecimalField(max_digits=5, decimal_places=2)  # 18%, 5%, etc.
    is_compound = models.BooleanField(default=False)  # if true, applied on base + other taxes
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "taxes"

    def __str__(self):
        return f"{self.name} ({self.rate}%)"


class FinancialYear(CompanyAwareModel, BaseModel):
    name = models.CharField(max_length=20)
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)
    is_closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="closed_financial_years",
    )

    class Meta:
        db_table = "financial_years"
        ordering = ["-start_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_fy_name_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.company.name})"

    def activate(self, user=None):
        if self.is_closed:
            raise ValidationError("Cannot activate a closed financial year.")
        FinancialYear.objects.filter(company=self.company, is_current=True).update(is_current=False)
        self.is_current = True
        self.save(update_fields=["is_current"])

    def close(self, user=None):
        if self.is_closed:
            raise ValidationError("Financial year is already closed.")
        self.is_closed = True
        self.is_current = False
        self.closed_at = timezone.now()
        self.closed_by = user
        self.save(update_fields=["is_closed", "is_current", "closed_at", "closed_by"])
