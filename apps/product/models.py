from django.db import models
from apps.core.models import BaseModel, CompanyAwareModel
from apps.accounting.models import Tax
from decimal import Decimal
from django.conf import settings
from PIL import Image
from io import BytesIO
from django.core.files.base import ContentFile


# --------------------------------------------------
# Unit of Measure (UOM)
# --------------------------------------------------
class UnitOfMeasure(CompanyAwareModel, BaseModel):
    """
    e.g. PCS, KG, LTR, BOX
    """

    name = models.CharField(max_length=50)
    code = models.CharField(max_length=10)
    is_weight_based = models.BooleanField(default=True)

    class Meta:
        db_table = "units_of_measure"
        ordering = ["name"]
        unique_together = [("company", "code"), ("company", "name")]

    def __str__(self):
        return self.code


# --------------------------------------------------
# Product Category
# --------------------------------------------------
class ProductCategory(CompanyAwareModel, BaseModel):
    """
    Hierarchical product categories
    """

    name = models.CharField(max_length=255)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        related_name="children",
        on_delete=models.SET_NULL
    )
    prefix = models.CharField(
        max_length=10,
        blank=True,
        help_text="Short prefix used to auto-generate packing box numbers (e.g. 'YRN', 'PKG')"
    )

    class Meta:
        db_table = "product_categories"
        ordering = ["name"]
        unique_together = ("company", "name", "parent")

    def __str__(self):
        return self.name


# --------------------------------------------------
# Product
# --------------------------------------------------
class ProductImage(CompanyAwareModel, BaseModel):
    """
    Multiple images per product (gallery, lab reports, or product shots)
    """
    product = models.ForeignKey(
        "Product",
        on_delete=models.CASCADE,
        related_name="images"
    )
    image = models.ImageField(upload_to="product_images/")
    thumbnail = models.ImageField(upload_to="product_images/thumbnails/", editable=False, null=True, blank=True)
    caption = models.CharField(max_length=255, blank=True)
    image_size = models.PositiveIntegerField(help_text="File size in bytes", blank=True, null=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "product_images"

    def __str__(self):
        return f"{self.product.product_code} - {self.id}"

    def save(self, *args, **kwargs):
        # Update image_size
        if self.image:
            self.image_size = self.image.size

            # Create thumbnail
            img = Image.open(self.image)
            img.thumbnail((200, 200))  # adjust size as needed

            thumb_io = BytesIO()
            img.save(thumb_io, img.format, quality=85)
            thumb_name = f"thumb_{self.image.name.split('/')[-1]}"
            self.thumbnail.save(thumb_name, ContentFile(thumb_io.getvalue()), save=False)

        super().save(*args, **kwargs)

class Product(CompanyAwareModel, BaseModel):
    """
    Yarn Manufacturing Product Master
    """

    PRODUCT_TYPE_CHOICES = (
        ("raw", "Raw Material"),
        ("semi", "Semi Finished"),
        ("finished", "Finished Yarn"),
        ("packing", "Packing Material"),
        ("waste", "Waste"),
    )

    # --------------------------------------------------
    # Identity
    # --------------------------------------------------
    product_code = models.CharField(
        max_length=50,
        unique=True,
        db_index=True
    )
    name = models.CharField(max_length=255, db_index=True)

    category = models.ForeignKey(
        ProductCategory,
        on_delete=models.PROTECT,
        related_name="products"
    )

    product_type = models.CharField(
        max_length=20,
        choices=PRODUCT_TYPE_CHOICES
    )

    # --------------------------------------------------
    # Yarn Specifications
    # --------------------------------------------------
    yarn_count = models.CharField(
        max_length=50,
        blank=True,
        help_text="e.g. 20s, 30s, 40s"
    )
    ply = models.PositiveIntegerField(
        null=True, blank=True
    )
    twist = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True, blank=True
    )

    # Composition
    composition = models.CharField(
        max_length=255,
        blank=True,
        help_text="Cotton 100%, Cotton 60% Polyester 40%"
    )

    # Quality & Shade
    quality = models.CharField(
        max_length=100,
        blank=True
    )
    shade = models.CharField(
        max_length=100,
        blank=True
    )

    # --------------------------------------------------
    # Units & Stock
    # --------------------------------------------------
    base_uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT
    )

    is_stock_item = models.BooleanField(default=True)
    batch_tracking = models.BooleanField(default=True)

    # --------------------------------------------------
    # Pricing
    # --------------------------------------------------
    purchase_price = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )
    selling_price = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    # --------------------------------------------------
    # Tax
    # --------------------------------------------------
    taxes = models.ManyToManyField(
        Tax,
        blank=True,
        related_name="products"
    )

    # --------------------------------------------------
    # Tally Integration
    # --------------------------------------------------
    tally_ledger_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Ledger name as it appears in Tally (e.g. 'Purchase - Cotton Yarn'). "
                  "Used in Tally export. Defaults to product name if left blank."
    )

    # --------------------------------------------------
    # Notes
    # --------------------------------------------------
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = "products"
        ordering = ["name"]
        unique_together = ("company", "product_code")
        indexes = [
            models.Index(fields=["product_code"]),
            models.Index(fields=["product_type"]),
            models.Index(fields=["yarn_count"]),
            models.Index(fields=["shade"]),
        ]

    def __str__(self):
        return f"{self.product_code} - {self.name}"


# --------------------------------------------------
# Product UOM Conversions (Weight per UOM)
# --------------------------------------------------
class ProductUOM(CompanyAwareModel, BaseModel):
    """
    Per-product UOM with conversion factor and weight.

    Convention: 1 [uom] = conversion_factor × [product.base_uom]

    Example (base_uom = KG):
        KG   → factor=1,    weight_grams=1000   (is_primary=True)
        PCS  → factor=0.25, weight_grams=250
        ROLL → factor=25,   weight_grams=25000
    """
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="uom_conversions"
    )
    uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        related_name="product_conversions"
    )
    conversion_factor = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="1 [this UOM] = conversion_factor × [base UOM]"
    )
    weight_grams = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        help_text="Weight per 1 unit of this UOM, in grams"
    )
    is_primary = models.BooleanField(
        default=False,
        help_text="Marks the base/primary UOM for this product (mirrors base_uom, factor=1)"
    )

    class Meta:
        db_table = "product_uom_conversions"
        unique_together = ("company", "product", "uom")
        ordering = ["-is_primary", "uom__name"]

    def __str__(self):
        return (
            f"{self.product.product_code} | "
            f"1 {self.uom.code} = {self.conversion_factor} {self.product.base_uom.code}"
        )

    def convert_to_base(self, qty):
        """Convert qty in this UOM to base UOM quantity."""
        return Decimal(str(qty)) * self.conversion_factor

    def convert_from_base(self, base_qty):
        """Convert base UOM quantity to this UOM quantity."""
        if not self.conversion_factor:
            raise ValueError("Conversion factor cannot be zero.")
        return Decimal(str(base_qty)) / self.conversion_factor

    def total_weight_grams(self, qty):
        """Total weight in grams for a given quantity in this UOM."""
        return Decimal(str(qty)) * self.weight_grams


class ProductMinimumStock(models.Model):
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name='minimum_stocks'
    )
    quantity = models.DecimalField(max_digits=15, decimal_places=3)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name='minimum_stocks')

    class Meta:
        db_table = "product_minimum_stocks"
        unique_together = ("product", "uom")

    def __str__(self):
        return f"{self.product.product_code} min {self.quantity} {self.uom.code}"


class ProductBatch(CompanyAwareModel, BaseModel):
    """
    Lot-wise yarn tracking
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="batches"
    )

    batch_number = models.CharField(max_length=100)
    manufacturing_date = models.DateField()
    expiry_date = models.DateField(null=True, blank=True)

    # Quality results
    strength = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    elongation = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    cv_percent = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )

    class Meta:
        db_table = "product_batches"
        unique_together = ("company", "product", "batch_number")

    def __str__(self):
        return f"{self.product.name} - {self.batch_number}"

    def calculate_tax_amount(self, amount):
        total_tax = Decimal("0.00")

        for tax in self.taxes.filter(active=True):
            total_tax += (amount * tax.rate) / 100

        return total_tax


class ProductSample(CompanyAwareModel, BaseModel):
    """
    Tracks yarn product samples for QA/testing with optional batch reference.
    """
    STATUS_CHOICES = (
        ("pending", "Pending"),
        ("tested", "Tested"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="samples"
    )
    batch = models.ForeignKey(
        ProductBatch,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="samples"
    )
    sample_number = models.CharField(max_length=50)
    sample_date = models.DateField(auto_now_add=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT)

    # Optional quality results
    strength = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    elongation = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    cv_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    remarks = models.TextField(blank=True)

    class Meta:
        db_table = "product_samples"
        unique_together = ("company", "sample_number")
        ordering = ["-sample_date"]

    def __str__(self):
        return f"{self.sample_number} - {self.product.name}"


class ProductSampleImage(CompanyAwareModel, BaseModel):
    """
    Stores multiple images per product sample.
    """
    sample = models.ForeignKey(
        ProductSample,
        on_delete=models.CASCADE,
        related_name="images"
    )
    image = models.ImageField(upload_to="sample_images/")
    caption = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "product_sample_images"

    def __str__(self):
        return f"{self.sample.sample_number} - {self.id}"