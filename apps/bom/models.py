from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError

from apps.core.models import CompanyAwareModel, BaseModel
from apps.product.models import Product, ProductUOM
from apps.suppliers.models import Supplier


FINISHED_TYPES = ("finished", "semi")
RAW_TYPES = ("raw", "semi", "packing")


# ======================================================================
# Attribute system
# ======================================================================

class ItemAttribute(CompanyAwareModel, BaseModel):
    """
    Defines an attribute TYPE that products can have.

    Examples:
        name="Size",     code="SIZE"
        name="Color",    code="COLOR"
        name="Material", code="MATERIAL"
        name="Finish",   code="FINISH"
        name="Grade",    code="GRADE"

    Attributes are company-scoped and reusable across any product.
    """

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=30)
    sort_order = models.PositiveIntegerField(default=0)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_attribute_code_per_company",
            ),
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_attribute_name_per_company",
            ),
        ]

    def __str__(self):
        return self.name


class ItemAttributeValue(CompanyAwareModel, BaseModel):
    """
    A specific value for an attribute.

    Examples (attribute=Size):
        value="8 inch",  code="8IN"
        value="10 inch", code="10IN"

    Examples (attribute=Color):
        value="Red",   code="RED"
        value="Blue",  code="BLUE"
        value="Black", code="BLACK"
    """

    attribute = models.ForeignKey(
        ItemAttribute,
        on_delete=models.PROTECT,
        related_name="values",
    )
    value = models.CharField(max_length=150)
    code = models.CharField(max_length=50)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["attribute__sort_order", "sort_order", "value"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "attribute", "value"],
                name="unique_attribute_value_per_company",
            ),
            models.UniqueConstraint(
                fields=["company", "attribute", "code"],
                name="unique_attribute_code_value_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.attribute.name}: {self.value}"


class ItemVariant(CompanyAwareModel, BaseModel):
    """
    A specific variant of a finished product defined by a set of attribute values.

    Example — Nylon Zipper variants:
        Variant 1:  Size=8 inch, Color=Red    → variant_name="8 inch / Red"
        Variant 2:  Size=8 inch, Color=Blue   → variant_name="8 inch / Blue"
        Variant 3:  Size=10 inch, Color=Red   → variant_name="10 inch / Red"

    Variants are OPTIONAL — a product can have BOMs without any variants.
    Each variant carries its own independent BOM.
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="variants",
        limit_choices_to={"product_type__in": list(FINISHED_TYPES)},
    )
    variant_code = models.CharField(
        max_length=60,
        help_text="Short identifier, e.g. 8IN-RED. Can be auto-generated.",
    )
    variant_name = models.CharField(
        max_length=255,
        help_text="Human-readable label, e.g. '8 inch / Red'. Auto-generated from values.",
    )
    sort_order = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=255, blank=True)

    # M2M to attribute values via the through table below
    attribute_values = models.ManyToManyField(
        ItemAttributeValue,
        through="ItemVariantValue",
        related_name="variants",
    )

    class Meta:
        ordering = ["product__name", "sort_order", "variant_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "product", "variant_code"],
                name="unique_variant_code_per_product",
            ),
        ]

    def __str__(self):
        return f"{self.product.name} — {self.variant_name}"

    def clean(self):
        super().clean()
        if self.product_id and self.product.product_type not in FINISHED_TYPES:
            raise ValidationError(
                {"product": "Only finished or semi-finished products can have variants."}
            )

    def generate_name(self) -> str:
        """
        Build the human-readable variant name from its attribute values,
        ordered by attribute sort_order.
        e.g.  Size=8 inch, Color=Red → "8 inch / Red"
        """
        values = (
            self.variant_values.select_related("attribute_value__attribute")
            .order_by("attribute_value__attribute__sort_order", "attribute_value__sort_order")
        )
        parts = [vv.attribute_value.value for vv in values]
        return " / ".join(parts) if parts else self.variant_code

    def sync_name(self) -> None:
        """Recompute variant_name from current values and save."""
        name = self.generate_name()
        ItemVariant.objects.filter(pk=self.pk).update(variant_name=name)
        self.variant_name = name


class ItemVariantValue(CompanyAwareModel):
    """
    Through table: ItemVariant ↔ ItemAttributeValue.

    Rules:
      - Each variant can have at most ONE value per attribute (enforced below).
      - Values from different attributes are all allowed.

    Example rows for "Nylon Zipper — 8 inch / Red":
        variant=V1, attribute_value=Size:8inch
        variant=V1, attribute_value=Color:Red
    """

    variant = models.ForeignKey(
        ItemVariant,
        on_delete=models.CASCADE,
        related_name="variant_values",
    )
    attribute_value = models.ForeignKey(
        ItemAttributeValue,
        on_delete=models.PROTECT,
        related_name="variant_assignments",
    )

    class Meta:
        # One attribute_value per variant — DB-level enforcement.
        # (attribute is derived from attribute_value; no partial index needed)
        constraints = [
            models.UniqueConstraint(
                fields=["variant", "attribute_value"],
                name="unique_value_per_variant",
            ),
        ]

    def __str__(self):
        return f"{self.variant} → {self.attribute_value}"

    def clean(self):
        super().clean()
        if not (self.variant_id and self.attribute_value_id):
            return

        attr_id = self.attribute_value.attribute_id

        # Enforce one value per attribute per variant (application-level for clarity).
        qs = ItemVariantValue.objects.filter(
            variant=self.variant,
            attribute_value__attribute_id=attr_id,
        )
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        if qs.exists():
            raise ValidationError(
                f"Variant already has a value for attribute "
                f"'{self.attribute_value.attribute.name}'."
            )

        # Ensure the value's company matches the variant's company.
        if self.attribute_value.company_id != self.variant.company_id:
            raise ValidationError(
                "Attribute value belongs to a different company."
            )


# ======================================================================
# BOM
# ======================================================================

class BOM(CompanyAwareModel, BaseModel):
    """
    Bill of Materials header.

    Ownership rules:
        item_variant IS NULL  →  BOM belongs directly to the item (no variant)
        item_variant IS SET   →  BOM belongs to a specific item variant

    Weight is always in GRAMS; total_weight_grams is auto-maintained.
    """

    bom_code = models.CharField(max_length=30, db_index=True)
    item = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="boms",
        limit_choices_to={"product_type__in": list(FINISHED_TYPES)},
    )
    item_variant = models.ForeignKey(
        ItemVariant,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="boms",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="boms",
        db_index=True,
    )
    customers = models.ManyToManyField(
        'customers.Customer',
        blank=True,
        related_name='boms',
    )
    version = models.PositiveIntegerField(default=1)
    total_weight_grams = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        default=0,
        help_text="Auto-calculated: sum of all raw material weights in grams.",
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "bom_code"],
                name="unique_bom_code_per_company",
            ),
        ]

    def __str__(self):
        variant_label = f" [{self.item_variant.variant_name}]" if self.item_variant_id else ""
        return f"{self.bom_code} · {self.item.name}{variant_label} v{self.version}"

    def clean(self):
        super().clean()

        if self.item_id and self.item.product_type not in FINISHED_TYPES:
            raise ValidationError(
                {"item": "BOM item must be finished or semi-finished."}
            )

        if self.item_variant_id and self.item_id:
            if self.item_variant.product_id != self.item_id:
                raise ValidationError(
                    {"item_variant": "The selected variant does not belong to this item."}
                )

        # One active BOM per (item, item_variant, supplier) — application-level because
        # MySQL does not support filtered unique indexes.
        if self.is_active and not self.is_deleted:
            qs = BOM.objects.filter(
                company_id=self.company_id,
                item_id=self.item_id,
                item_variant_id=self.item_variant_id,
                supplier_id=self.supplier_id,
                is_active=True,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                variant_info = (
                    f" [{self.item_variant.variant_name}]" if self.item_variant_id else ""
                )
                supplier_info = (
                    f" / {self.supplier.name}" if self.supplier_id else ""
                )
                raise ValidationError(
                    f"An active BOM already exists for '{self.item.name}'{variant_info}{supplier_info}. "
                    "Deactivate it first."
                )

    def recalculate_total_weight(self) -> None:
        """
        Recompute total_weight_grams from active BOM lines.
        Mirrors the frontend: qty × ProductUOM.weight_grams for each line.
        """
        bom_item_rows = list(
            self.bom_items.values("weight_grams", "uom", "raw_material_id")
        )
        if not bom_item_rows:
            BOM.objects.filter(pk=self.pk).update(total_weight_grams=Decimal("0"))
            self.total_weight_grams = Decimal("0")
            return

        product_ids = {r["raw_material_id"] for r in bom_item_rows}
        uom_codes = {r["uom"] for r in bom_item_rows if r["uom"]}

        # (product_id, uom_code) → weight_grams per unit  (matches frontend lookup)
        puom_map: dict[tuple, Decimal] = {
            (pu.product_id, pu.uom.code): pu.weight_grams
            for pu in ProductUOM.objects.filter(
                company=self.company,
                product_id__in=product_ids,
                uom__code__in=uom_codes,
            ).select_related("uom")
        }

        total = Decimal("0")
        for row in bom_item_rows:
            weight_per_unit = puom_map.get((row["raw_material_id"], row["uom"]))
            if weight_per_unit:
                total += row["weight_grams"] * weight_per_unit

        self.total_weight_grams = total
        BOM.objects.filter(pk=self.pk).update(total_weight_grams=total)


class BOMItem(CompanyAwareModel, BaseModel):
    """
    One raw-material line in a BOM.

    Supports practical yield-based definition (e.g. 1 ROLL -> 300 PCS with 5% wastage)
    as well as direct per-piece consumption (e.g. 1 PCS Slider -> 1 PC).

    `weight_grams` always stores the exact per-piece consumption in `uom` (6 decimal places)
    so Job Work Cutting Sheets, Material Issues, and Production scale accurately:
        weight_grams = (input_qty / output_pieces) * (1 + wastage_percent / 100)
    """

    bom = models.ForeignKey(BOM, on_delete=models.CASCADE, related_name="bom_items")
    raw_material = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="used_in_boms",
        limit_choices_to={"product_type__in": list(RAW_TYPES)},
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="bom_items",
    )
    input_qty = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal("1"),
        help_text="Practical input quantity of this raw material (e.g. 1 ROLL, 1 KG, 1 PCS).",
    )
    output_pieces = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal("1"),
        help_text="Number of finished pieces produced from input_qty (e.g. 308 pcs from 1 ROLL).",
    )
    wastage_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0"),
        help_text="Optional cutting/process wastage buffer percentage (e.g. 5.00 for 5%).",
    )
    weight_grams = models.DecimalField(
        max_digits=16,
        decimal_places=6,
        help_text="Exact consumption of this raw material per 1 finished piece (in uom).",
    )
    uom = models.CharField(
        max_length=10,
        default="g",
        help_text="Unit of measure code (e.g. ROLL, PCS, KG, MTR, g).",
    )
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["raw_material__name"]
        # DB-level uniqueness omitted: soft-delete would cause false conflicts.
        # Duplicate check enforced in BOMService._validate_bom_lines().

    def __str__(self):
        return f"{self.bom.bom_code} → {self.raw_material.name} ({self.input_qty} {self.uom} / {self.output_pieces} pcs)"

    @staticmethod
    def compute_per_piece(input_qty, output_pieces, wastage_percent=Decimal("0")) -> Decimal:
        inp = Decimal(str(input_qty))
        out = Decimal(str(output_pieces))
        waste = Decimal(str(wastage_percent or 0))
        if inp <= 0 or out <= 0:
            raise ValidationError("Input quantity and output pieces must both be greater than zero.")
        if waste < 0 or waste >= 100:
            raise ValidationError("Wastage percentage must be between 0 and 99.99%.")
        factor = Decimal("1") + (waste / Decimal("100"))
        return ((inp / out) * factor).quantize(Decimal("0.000001"))

    @property
    def effective_pieces_per_unit(self) -> Decimal:
        """Net usable finished pieces produced from 1 unit of this raw material (after wastage)."""
        if not self.weight_grams or self.weight_grams <= 0:
            return Decimal("0")
        return (Decimal("1") / self.weight_grams).quantize(Decimal("0.01"))

    def clean(self):
        super().clean()

        if self.raw_material_id and self.raw_material.product_type not in RAW_TYPES:
            raise ValidationError(
                {"raw_material": "Raw material must be raw, semi-finished, or packing."}
            )

        if self.bom_id and self.raw_material_id:
            if self.raw_material_id == self.bom.item_id:
                raise ValidationError(
                    {"raw_material": "Raw material cannot be the same as the finished item."}
                )

        if self.input_qty is not None and self.input_qty <= 0:
            raise ValidationError({"input_qty": "Input quantity must be greater than zero."})

        if self.output_pieces is not None and self.output_pieces <= 0:
            raise ValidationError({"output_pieces": "Output pieces must be greater than zero."})

        if self.wastage_percent is not None and (self.wastage_percent < 0 or self.wastage_percent >= 100):
            raise ValidationError({"wastage_percent": "Wastage must be between 0 and 99.99%."})

        if self.weight_grams is not None and self.weight_grams <= 0:
            raise ValidationError({"weight_grams": "Quantity per piece must be greater than zero."})
