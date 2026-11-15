from django.db import models
from decimal import Decimal
from apps.core.models import BaseModel, CompanyAwareModel
from apps.product.models import Product, UnitOfMeasure

def generate_entry_number(model):
    last = model.all_objects.order_by("-id").first()
    next_id = 1 if not last else last.id + 1
    return f"PE-{next_id:05d}"

class ProductionEntry(CompanyAwareModel, BaseModel):
    STATUS_CHOICES = (
        ("draft", "Draft"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    )

    entry_number = models.CharField(max_length=50, unique=True, blank=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='production_entries')
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name='production_entries')
    production_date = models.DateField()
    sales_order = models.ForeignKey(
        'sales.SalesOrder',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='production_entries'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    remarks = models.TextField(blank=True)
    financial_year = models.ForeignKey(
        "accounting.FinancialYear", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="production_entries",
    )

    class Meta:
        db_table = "production_entries"
        ordering = ["-id"]

    def save(self, *args, **kwargs):
        if not self.entry_number:
            self.entry_number = generate_entry_number(ProductionEntry)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.entry_number


class ProductionEntryItem(models.Model):
    production_entry = models.ForeignKey(
        ProductionEntry, on_delete=models.CASCADE, related_name='items'
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "production_entry_items"
