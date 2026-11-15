from django.db import models
from apps.core.models import BaseModel, CompanyAwareModel
from apps.suppliers.models import Supplier
from apps.product.models import Product, UnitOfMeasure


class SupplierRateMaster(CompanyAwareModel, BaseModel):
    """
    Negotiated price agreement between a supplier and a product over a date range.
    Rate tiers (qty bands + per-UOM rates) live in SupplierRateTier.
    """

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        related_name="rate_masters",
        db_index=True,
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="supplier_rates",
        db_index=True,
    )

    effective_date = models.DateField(db_index=True)
    expiry_date = models.DateField(null=True, blank=True, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "supplier_rate_masters"
        ordering = ["supplier__name", "product__name", "-effective_date"]
        indexes = [
            models.Index(fields=["supplier", "product"]),
            models.Index(fields=["effective_date"]),
            models.Index(fields=["expiry_date"]),
        ]

    def __str__(self):
        return f"{self.supplier.name} – {self.product.name} (from {self.effective_date})"


class SupplierRateTier(models.Model):
    """
    A quantity-range pricing tier within a SupplierRateMaster.
    from_qty is inclusive; to_qty is inclusive and nullable (open-ended).
    """

    rate_master = models.ForeignKey(
        SupplierRateMaster,
        on_delete=models.CASCADE,
        related_name="tiers",
    )
    uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        related_name="supplier_rate_tiers",
    )
    from_qty = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        help_text="Range start quantity (inclusive)",
    )
    to_qty = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Range end quantity (inclusive). Null = open-ended.",
    )
    rate = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        help_text="Price per unit in the given UOM for this qty range",
    )

    class Meta:
        db_table = "supplier_rate_tiers"
        ordering = ["from_qty"]

    def __str__(self):
        end = f"–{self.to_qty}" if self.to_qty is not None else "+"
        return f"{self.from_qty}{end} → {self.rate} / {self.uom.code}"
