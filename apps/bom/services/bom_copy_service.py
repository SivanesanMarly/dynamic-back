from django.db import transaction
from django.core.exceptions import ValidationError

from apps.bom.models import BOM, BOMItem, ItemVariant, FINISHED_TYPES
from apps.bom.services.bom_service import BOMService
from apps.product.models import Product


class BOMCopyService:
    """
    Non-destructive copy/duplicate operations for BOMs.

    Three operations:
        duplicate_bom           – same item+variant, version+1, original deactivated
        copy_bom_to_variant     – same item, different variant, version 1
        copy_bom_to_item        – different item (optionally different variant), version 1
    """

    # ------------------------------------------------------------------
    # 1. Duplicate — same item+variant, bump version, deactivate original
    # ------------------------------------------------------------------

    @staticmethod
    @transaction.atomic
    def duplicate_bom(bom_id: int, company, user=None) -> BOM:
        """
        Create a new BOM for the same item+variant with version incremented by 1.
        The source BOM is left untouched (stays active).
        The new copy starts active; activate/deactivate manually as needed.
        """
        source = BOMCopyService._locked_bom_with_lines(bom_id, company)

        new_bom = BOM.objects.create(
            company=company,
            bom_code="__INIT__",
            item=source.item,
            item_variant=source.item_variant,
            supplier=source.supplier,
            version=source.version + 1,
            remarks=f"Duplicated from {source.bom_code}. {source.remarks}".strip(),
            is_active=True,
            created_by=user,
            updated_by=user,
        )
        new_bom.bom_code = f"BOM-{new_bom.pk:06d}"
        BOM.objects.filter(pk=new_bom.pk).update(bom_code=new_bom.bom_code)

        BOMCopyService._clone_lines(source, new_bom, company, user)
        new_bom.recalculate_total_weight()
        return new_bom

    # ------------------------------------------------------------------
    # 2. Copy to variant — same item, different variant
    # ------------------------------------------------------------------

    @staticmethod
    @transaction.atomic
    def copy_bom_to_variant(
        bom_id: int, target_variant_id: int, company, user=None
    ) -> BOM:
        """
        Copy a BOM's line items to another variant of the SAME item.

        Example:
            Source: Nylon Zipper [8 inch / Red]
            Target: Nylon Zipper [8 inch / Blue]

        Raw material list and weights are copied verbatim; the caller
        can then call update_bom to adjust weights for the new variant.
        """
        source = BOMCopyService._locked_bom_with_lines(bom_id, company)

        try:
            target_variant = ItemVariant.objects.get(
                pk=target_variant_id, company=company, is_deleted=False
            )
        except ItemVariant.DoesNotExist:
            raise ValidationError(f"ItemVariant ID {target_variant_id} not found.")

        if target_variant.product_id != source.item_id:
            raise ValidationError(
                f"Target variant '{target_variant.variant_name}' belongs to product "
                f"'{target_variant.product.name}', not '{source.item.name}'."
            )

        if source.item_variant_id == target_variant_id:
            raise ValidationError(
                "Source and target variants are the same. Use duplicate_bom instead."
            )

        BOMService._assert_no_active_bom(company, source.item, target_variant)

        source_variant_label = (
            source.item_variant.variant_name if source.item_variant_id else "no variant"
        )

        new_bom = BOM.objects.create(
            company=company,
            bom_code="__INIT__",
            item=source.item,
            item_variant=target_variant,
            version=1,
            remarks=(
                f"Copied from {source.bom_code} "
                f"({source_variant_label} → {target_variant.variant_name})."
            ),
            is_active=True,
            created_by=user,
            updated_by=user,
        )
        new_bom.bom_code = f"BOM-{new_bom.pk:06d}"
        BOM.objects.filter(pk=new_bom.pk).update(bom_code=new_bom.bom_code)

        BOMCopyService._clone_lines(source, new_bom, company, user)
        new_bom.recalculate_total_weight()
        return new_bom

    # ------------------------------------------------------------------
    # 3. Copy to item — different finished item
    # ------------------------------------------------------------------

    @staticmethod
    @transaction.atomic
    def copy_bom_to_item(
        bom_id: int,
        target_item_id: int,
        company,
        target_variant_id: int | None = None,
        user=None,
    ) -> BOM:
        """
        Copy a BOM's raw-material lines to a completely different finished item.

        Example:
            Source: Nylon Zipper BOM
            Target: Plastic Zipper BOM (same raw materials, different finished item)
        """
        source = BOMCopyService._locked_bom_with_lines(bom_id, company)

        try:
            target_item = Product.objects.get(
                pk=target_item_id, company=company, is_deleted=False
            )
        except Product.DoesNotExist:
            raise ValidationError(f"Product ID {target_item_id} not found.")

        if target_item.product_type not in FINISHED_TYPES:
            raise ValidationError(
                f"Target item '{target_item.name}' must be finished or semi-finished."
            )

        if target_item.pk == source.item_id:
            raise ValidationError(
                "Source and target items are the same. Use duplicate_bom instead."
            )

        # Guard: target item must not appear as a raw material in the source BOM.
        if source.bom_items.filter(raw_material_id=target_item.pk, is_deleted=False).exists():
            raise ValidationError(
                f"Target item '{target_item.name}' is already a raw material in the "
                "source BOM — circular reference prevented."
            )

        target_variant = None
        if target_variant_id:
            target_variant = BOMService._fetch_variant(target_variant_id, target_item, company)

        BOMService._assert_no_active_bom(company, target_item, target_variant)

        new_bom = BOM.objects.create(
            company=company,
            bom_code="__INIT__",
            item=target_item,
            item_variant=target_variant,
            version=1,
            remarks=(
                f"Copied from {source.bom_code} ({source.item.name} → {target_item.name})."
            ),
            is_active=True,
            created_by=user,
            updated_by=user,
        )
        new_bom.bom_code = f"BOM-{new_bom.pk:06d}"
        BOM.objects.filter(pk=new_bom.pk).update(bom_code=new_bom.bom_code)

        BOMCopyService._clone_lines(source, new_bom, company, user)
        new_bom.recalculate_total_weight()
        return new_bom

    # ------------------------------------------------------------------
    # 4. Copy with new supplier — same item+variant, new supplier, version 1
    # ------------------------------------------------------------------

    @staticmethod
    @transaction.atomic
    def copy_bom_with_supplier(bom_id: int, supplier_id: int | None, company, user=None) -> BOM:
        """
        Copy a BOM's raw-material lines to a new BOM linked to a different supplier.
        The source BOM is left untouched.
        """
        from apps.suppliers.models import Supplier
        source = BOMCopyService._locked_bom_with_lines(bom_id, company)

        supplier = None
        if supplier_id:
            try:
                supplier = Supplier.objects.get(pk=supplier_id, company=company, is_deleted=False)
            except Supplier.DoesNotExist:
                raise ValidationError(f"Supplier ID {supplier_id} not found.")

        BOMService._assert_no_active_bom(company, source.item, source.item_variant, supplier=supplier)

        supplier_label = supplier.name if supplier else "no supplier"
        new_bom = BOM.objects.create(
            company=company,
            bom_code="__INIT__",
            item=source.item,
            item_variant=source.item_variant,
            supplier=supplier,
            version=1,
            remarks=f"Copied from {source.bom_code} for {supplier_label}.",
            is_active=True,
            created_by=user,
            updated_by=user,
        )
        new_bom.bom_code = f"BOM-{new_bom.pk:06d}"
        BOM.objects.filter(pk=new_bom.pk).update(bom_code=new_bom.bom_code)

        BOMCopyService._clone_lines(source, new_bom, company, user)
        new_bom.recalculate_total_weight()
        return new_bom

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _locked_bom_with_lines(bom_id: int, company) -> BOM:
        try:
            bom = (
                BOM.objects.select_for_update()
                .prefetch_related("bom_items__raw_material", "customers")
                .get(pk=bom_id, company=company, is_deleted=False)
            )
        except BOM.DoesNotExist:
            raise ValidationError(f"BOM ID {bom_id} not found.")

        if not bom.bom_items.filter(is_deleted=False).exists():
            raise ValidationError(f"BOM {bom.bom_code} has no active lines to copy.")
        return bom

    @staticmethod
    def _clone_lines(source: BOM, target: BOM, company, user) -> None:
        lines = source.bom_items.filter(is_deleted=False).select_related("raw_material")
        objs = [
            BOMItem(
                company=company,
                bom=target,
                raw_material=line.raw_material,
                supplier=line.supplier,
                input_qty=line.input_qty,
                output_pieces=line.output_pieces,
                wastage_percent=line.wastage_percent,
                weight_grams=line.weight_grams,
                uom=line.uom,
                remarks=line.remarks,
                created_by=user,
                updated_by=user,
            )
            for line in lines
        ]
        BOMItem.objects.bulk_create(objs)
        # Copy customers M2M
        source_customers = source.customers.all()
        if source_customers.exists():
            target.customers.set(source_customers)
