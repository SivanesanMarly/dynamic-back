from django.db import models
from apps.core.models import BaseModel, CompanyAwareModel
from apps.customers.models import Customer
from apps.product.models import Product, UnitOfMeasure


class CustomerRateMaster(CompanyAwareModel, BaseModel):
    """
    Agreed selling rates for specific products offered to a customer.
    Multiple date-bounded rates can exist per customer+product pair.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="rate_masters",
        db_index=True,
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="customer_rate_masters",
        db_index=True,
    )
    uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        related_name="customer_rate_masters",
    )

    rate = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        help_text="Selling price per unit in the given UOM",
    )
    minimum_order_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=1,
    )

    effective_date = models.DateField(db_index=True)
    expiry_date = models.DateField(null=True, blank=True, db_index=True)

    notes = models.TextField(blank=True)

    class Meta:
        db_table = "customer_rate_masters"
        ordering = ["customer__name", "product__name", "-effective_date"]
        indexes = [
            models.Index(fields=["customer", "product"]),
            models.Index(fields=["effective_date"]),
            models.Index(fields=["expiry_date"]),
        ]

    def __str__(self):
        return f"{self.customer.name} – {self.product.name} @ {self.rate} (from {self.effective_date})"
