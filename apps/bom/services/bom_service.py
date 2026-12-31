from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.bom.models import BOM, BOMItem, ItemVariant, FINISHED_TYPES, RAW_TYPES
from apps.product.models import Product


class BOMService:
    """
    CRUD operations for Bill of Materials.

    All mutating methods are wrapped in transaction.atomic.
    select_for_update() guards concurrent writes to the same BOM rows.
    """

    # ------------------------------------------------------------------
    # Public CRUD
    # ------------------------------------------------------------------

    @staticmethod
    @transaction.atomic
    def create_bom(
        company,
        item_id: int,
        bom_lines: list[dict],
        item_variant_id: int | None = None,
        supplier_id: int | None = None,
        customer_ids: list[int] | None = None,
        remarks: str = "",
        user=None,
    ) -> BOM:
        """
        Create a new active BOM with its raw-material lines.

        Args:
            company:          Company instance (from request.company)
            item_id:          PK of the finished/semi-finished Product
            bom_lines:        [{'raw_material_id': int, 'weight_grams': Decimal, 'remarks': str}, ...]
            item_variant_id:  Optional PK of ItemVariant
            supplier_id:      Optional PK of Supplier
            remarks:          BOM-level notes
            user:             Request user for audit trail
        """
        from apps.suppliers.models import Supplier as SupplierModel
        item = BOMService._fetch_item(item_id, company)
        variant = BOMService._fetch_variant(item_variant_id, item, company) if item_variant_id else None
        supplier = None
        if supplier_id:
            try:
                supplier = SupplierModel.objects.get(pk=supplier_id, company=company, is_deleted=False)
            except SupplierModel.DoesNotExist:
                raise ValidationError(f"Supplier ID {supplier_id} not found.")

        BOMService._assert_no_active_bom(company, item, variant, supplier=supplier)
        BOMService._validate_bom_lines(bom_lines, item, company)

        bom = BOM(
            company=company,
            bom_code="__INIT__",
            item=item,
            item_variant=variant,
            supplier=supplier,
            remarks=remarks,
            is_active=True,
            created_by=user,
            updated_by=user,
        )
        bom.save()
        # Use auto-increment PK to guarantee a unique, human-readable code.
        bom.bom_code = f"BOM-{bom.pk:06d}"
        BOM.objects.filter(pk=bom.pk).update(bom_code=bom.bom_code)

        BOMService._bulk_create_lines(bom, bom_lines, company, user)
        bom.recalculate_total_weight()
        if customer_ids:
            from apps.customers.models import Customer as CustomerModel
            bom.customers.set(
                CustomerModel.objects.filter(pk__in=customer_ids, company=company, is_deleted=False)
            )
        return bom

    _UNSET = object()

    @staticmethod
    @transaction.atomic
    def update_bom(
        bom_id: int,
        company,
        bom_lines: list[dict] | None = None,
        remarks: str | None = None,
        item_variant_id=None,
        update_variant: bool = False,
        supplier_id=None,
        update_supplier: bool = False,
        customer_ids=None,
        update_customers: bool = False,
        user=None,
    ) -> BOM:
        """
        Update BOM remarks and/or replace all line items.

        Line replacement uses full-replace strategy: existing lines are
        soft-deleted and new ones are bulk-created atomically.
        """
        from apps.suppliers.models import Supplier as SupplierModel
        bom = BOM.objects.select_for_update().get(
            pk=bom_id, company=company, is_deleted=False
        )

        if remarks is not None:
            bom.remarks = remarks

        if update_variant:
            if item_variant_id is None:
                bom.item_variant = None
            else:
                variant = BOMService._fetch_variant(item_variant_id, bom.item, company)
                bom.item_variant = variant

        if update_supplier:
            if supplier_id is None:
                bom.supplier = None
            else:
                try:
                    bom.supplier = SupplierModel.objects.get(pk=supplier_id, company=company, is_deleted=False)
                except SupplierModel.DoesNotExist:
                    raise ValidationError(f"Supplier ID {supplier_id} not found.")

        if bom_lines is not None:
            if not bom_lines:
                raise ValidationError("BOM must contain at least one raw material.")

            BOMService._validate_bom_lines(bom_lines, bom.item, company)

            BOMItem.objects.filter(bom=bom).update(
                is_deleted=True,
                is_active=False,
                deleted_at=timezone.now(),
                deleted_by=user,
            )
            BOMService._bulk_create_lines(bom, bom_lines, company, user)

        if update_customers:
            from apps.customers.models import Customer as CustomerModel
            if customer_ids:
                bom.customers.set(
                    CustomerModel.objects.filter(pk__in=customer_ids, company=company, is_deleted=False)
                )
            else:
                bom.customers.clear()

        bom.updated_by = user
        update_fields = ["remarks", "updated_by", "updated_at"]
        if update_variant:
            update_fields.append("item_variant")
        if update_supplier:
            update_fields.append("supplier")
        bom.save(update_fields=update_fields)
        bom.recalculate_total_weight()
        return bom

    @staticmethod
    @transaction.atomic
    def activate_bom(bom_id: int, company, user=None) -> BOM:
        bom = BOM.objects.select_for_update().get(
            pk=bom_id, company=company, is_deleted=False
        )
        BOMService._assert_no_active_bom(company, bom.item, bom.item_variant, exclude_pk=bom.pk)
        bom.is_active = True
        bom.updated_by = user
        bom.save(update_fields=["is_active", "updated_by", "updated_at"])
        return bom

    @staticmethod
    @transaction.atomic
    def deactivate_bom(bom_id: int, company, user=None) -> BOM:
        bom = BOM.objects.select_for_update().get(
            pk=bom_id, company=company, is_deleted=False
        )
        bom.is_active = False
        bom.updated_by = user
        bom.save(update_fields=["is_active", "updated_by", "updated_at"])
        return bom

    @staticmethod
    @transaction.atomic
    def delete_bom(bom_id: int, company, user=None) -> None:
        """Soft-delete a BOM and cascade soft-delete its lines."""
        bom = BOM.objects.select_for_update().get(
            pk=bom_id, company=company, is_deleted=False
        )
        now = timezone.now()
        BOMItem.objects.filter(bom=bom).update(
            is_deleted=True,
            is_active=False,
            deleted_at=now,
            deleted_by=user,
        )
        bom.soft_delete(user=user)

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------

    @staticmethod
    def get_bom(bom_id: int, company) -> BOM:
        return (
            BOM.objects.select_related("item", "item_variant")
            .prefetch_related(
                "item_variant__variant_values__attribute_value__attribute",
                "bom_items__raw_material__base_uom",
            )
            .get(pk=bom_id, company=company, is_deleted=False)
        )

    @staticmethod
    def get_active_bom_for_item(
        item_id: int, company, item_variant_id: int | None = None
    ) -> BOM:
        """Return the single active BOM for a given item (and optional variant)."""
        return (
            BOM.objects.select_related("item", "item_variant")
            .prefetch_related("bom_items__raw_material__base_uom")
            .get(
                company=company,
                item_id=item_id,
                item_variant_id=item_variant_id,
                is_active=True,
                is_deleted=False,
            )
        )

    @staticmethod
    def list_boms(company, item_id: int | None = None, is_active: bool | None = None):
        qs = (
            BOM.objects.filter(company=company, is_deleted=False)
            .select_related("item", "item_variant")
            .prefetch_related("bom_items__raw_material")
        )
        if item_id is not None:
            qs = qs.filter(item_id=item_id)
        if is_active is not None:
            qs = qs.filter(is_active=is_active)
        return qs

    # ------------------------------------------------------------------
    # Variant helpers (used by services and views)
    # ------------------------------------------------------------------

    @staticmethod
    def _fetch_item(item_id: int, company) -> Product:
        try:
            item = Product.objects.get(pk=item_id, company=company, is_deleted=False)
        except Product.DoesNotExist:
            raise ValidationError(f"Product ID {item_id} not found.")
        if item.product_type not in FINISHED_TYPES:
            raise ValidationError(
                f"'{item.name}' must be a finished or semi-finished product."
            )
        return item

    @staticmethod
    def _fetch_variant(variant_id: int, item: Product, company) -> ItemVariant:
        try:
            variant = ItemVariant.objects.get(pk=variant_id, company=company, is_deleted=False)
        except ItemVariant.DoesNotExist:
            raise ValidationError(f"ItemVariant ID {variant_id} not found.")
        if variant.product_id != item.pk:
            raise ValidationError(
                f"Variant '{variant.variant_name}' does not belong to '{item.name}'."
            )
        return variant

    @staticmethod
    def _assert_no_active_bom(company, item, variant, supplier=None, exclude_pk: int | None = None):
        qs = BOM.objects.filter(
            company=company,
            item=item,
            item_variant=variant,
            supplier=supplier,
            is_active=True,
            is_deleted=False,
        )
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        if qs.exists():
            variant_info = f" [{variant.variant_name}]" if variant else ""
            supplier_info = f" / {supplier.name}" if supplier else ""
            raise ValidationError(
                f"An active BOM already exists for '{item.name}'{variant_info}{supplier_info}. "
                "Deactivate it first."
            )

    @staticmethod
    def _validate_bom_lines(bom_lines: list[dict], finished_item: Product, company) -> None:
        if not bom_lines:
            raise ValidationError("BOM must contain at least one raw material.")

        rm_ids = [d["raw_material_id"] for d in bom_lines]
        if len(rm_ids) != len(set(rm_ids)):
            raise ValidationError("Duplicate raw materials in BOM lines.")

        products = {
            p.pk: p
            for p in Product.objects.filter(
                pk__in=rm_ids, company=company, is_deleted=False
            )
        }

        for line in bom_lines:
            rm_id = line["raw_material_id"]
            weight = line.get("weight_grams", 0)

            if rm_id not in products:
                raise ValidationError(f"Product ID {rm_id} not found.")

            rm = products[rm_id]

            if rm.product_type not in RAW_TYPES:
                raise ValidationError(
                    f"'{rm.name}' must be raw, semi-finished, or packing "
                    f"(current type: {rm.product_type})."
                )

            if rm.pk == finished_item.pk:
                raise ValidationError(
                    f"Raw material '{rm.name}' cannot be the same as the finished item."
                )

            if weight <= 0:
                uom = line.get("uom", "g")
                raise ValidationError(
                    f"Quantity for '{rm.name}' must be greater than zero (got {weight} {uom})."
                )

    @staticmethod
    def _bulk_create_lines(bom: BOM, bom_lines: list[dict], company, user) -> None:
        from apps.suppliers.models import Supplier as SupplierModel
        rm_ids = [d["raw_material_id"] for d in bom_lines]
        products = {
            p.pk: p for p in Product.objects.filter(pk__in=rm_ids, company=company)
        }
        supplier_ids = {d["supplier_id"] for d in bom_lines if d.get("supplier_id")}
        suppliers = {}
        if supplier_ids:
            suppliers = {
                s.pk: s
                for s in SupplierModel.objects.filter(
                    pk__in=supplier_ids, company=company, is_deleted=False
                )
            }
        objs = [
            BOMItem(
                company=company,
                bom=bom,
                raw_material=products[d["raw_material_id"]],
                supplier=suppliers.get(d["supplier_id"]) if d.get("supplier_id") else None,
                input_qty=d.get("input_qty", d["weight_grams"]),
                output_pieces=d.get("output_pieces", 1),
                wastage_percent=d.get("wastage_percent", 0),
                weight_grams=d["weight_grams"],
                uom=d.get("uom", "PCS"),
                remarks=d.get("remarks", ""),
                created_by=user,
                updated_by=user,
            )
            for d in bom_lines
        ]
        BOMItem.objects.bulk_create(objs)
