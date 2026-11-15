"""
BOM ↔ Production integration service.

FUTURE FLOW
───────────
Production Order (item, item_variant, produced_qty_grams)
        │
        ▼
 BOMProductionService.get_material_requirements()
        │
        ▼
 List of MaterialRequirement(product, weight_grams, uom)
        │
        ▼
 For each material → StockService.issue_to_department()
        │
        ▼
 StockLedgerEntry created per raw material
        │
        ▼
 StockService.finished_goods_inward()   ← completed FG
"""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.bom.models import BOM
from apps.bom.services.bom_service import BOMService


@dataclass
class MaterialRequirement:
    """One raw-material line scaled to the production quantity."""
    product_id: int
    product_name: str
    product_code: str
    required_weight_grams: Decimal
    uom_id: int | None
    uom_code: str | None


class BOMProductionService:
    """
    Calculate raw-material requirements for a production run.

    Usage:
        requirements = BOMProductionService.get_material_requirements(
            item_id=42,
            company=request.company,
            produced_qty_grams=Decimal("500"),
            item_variant_id=3,   # None if item has no variants
        )
        for req in requirements:
            StockService.issue_to_department(...)
    """

    @staticmethod
    def get_material_requirements(
        item_id: int,
        company,
        produced_qty_grams: Decimal,
        item_variant_id: int | None = None,
    ) -> list[MaterialRequirement]:
        """
        Return a scaled list of raw-material requirements.

        produced_qty_grams is the total finished-goods weight for this run.
        Each raw material is scaled proportionally to the BOM total weight.

        Example:
            BOM total = 100 g  (Tape 50 g, Slider 30 g, Teeth 20 g)
            produced_qty_grams = 500 g
            scale_factor = 500 / 100 = 5×
            → Tape 250 g, Slider 150 g, Teeth 100 g
        """
        if produced_qty_grams <= 0:
            raise ValidationError("produced_qty_grams must be greater than zero.")

        try:
            bom = BOMService.get_active_bom_for_item(item_id, company, item_variant_id)
        except BOM.DoesNotExist:
            variant_msg = f" (variant ID {item_variant_id})" if item_variant_id else ""
            raise ValidationError(
                f"No active BOM found for product ID {item_id}{variant_msg}."
            )

        if bom.total_weight_grams <= 0:
            raise ValidationError(
                f"BOM {bom.bom_code} has zero total weight — cannot scale."
            )

        scale = produced_qty_grams / bom.total_weight_grams

        return [
            MaterialRequirement(
                product_id=line.raw_material.pk,
                product_name=line.raw_material.name,
                product_code=line.raw_material.product_code,
                required_weight_grams=(line.weight_grams * scale).quantize(Decimal("0.001")),
                uom_id=line.raw_material.base_uom_id,
                uom_code=line.raw_material.base_uom.code if line.raw_material.base_uom_id else None,
            )
            for line in bom.bom_items.filter(is_deleted=False).select_related(
                "raw_material__base_uom"
            )
        ]

    @staticmethod
    def validate_stock_availability(
        requirements: list[MaterialRequirement],
        warehouse,
        company,
    ) -> list[dict]:
        """
        Check whether warehouse stock covers every requirement.
        Returns a list of shortage dicts (empty list = all clear).

        Each shortage: {product_id, product_name, required, available, shortage}
        """
        from apps.inventory.models import Stock

        shortages = []
        for req in requirements:
            try:
                stock = Stock.objects.get(
                    company=company,
                    warehouse=warehouse,
                    product_id=req.product_id,
                    uom_id=req.uom_id,
                )
                available = stock.quantity
            except Stock.DoesNotExist:
                available = Decimal("0")

            if available < req.required_weight_grams:
                shortages.append({
                    "product_id": req.product_id,
                    "product_name": req.product_name,
                    "required": req.required_weight_grams,
                    "available": available,
                    "shortage": req.required_weight_grams - available,
                })

        return shortages
