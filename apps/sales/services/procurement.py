from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from rest_framework.exceptions import ValidationError


@transaction.atomic
def generate_procurement(sales_order, user, company):
    """
    For an approved Sales Order:
    1. Resolve BOM for each line item.
    2. For each BOM component, check available stock (current - already reserved).
    3. Reserve what is available; track shortfall.
    4. Create draft PurchaseOrder(s) for shortfall items grouped by BOM supplier.

    Returns a summary dict.
    """
    from apps.bom.models import BOM
    from apps.inventory.models import Stock, StockReservation
    from apps.product.models import UnitOfMeasure
    from apps.purchases.models import PurchaseOrder, PurchaseOrderItem

    if sales_order.status != 'approved':
        raise ValidationError("Only approved sales orders can generate procurement.")

    if StockReservation.objects.filter(
        company=company, sales_order=sales_order, is_released=False
    ).exists():
        raise ValidationError(
            "Procurement already generated for this sales order. "
            "Cancel to release existing reservations first."
        )

    reservations_to_create = []
    # key = (supplier_id_or_None, product_id, uom_id)
    shortfall_map: dict = {}
    items_without_bom: list[str] = []

    for so_item in sales_order.items.select_related('item', 'item_variant', 'uom'):
        bom = _find_bom(company, so_item)

        if not bom:
            items_without_bom.append(so_item.item.name)
            continue

        for bom_item in bom.bom_items.select_related('raw_material').filter(is_deleted=False):
            try:
                uom_obj = UnitOfMeasure.objects.get(company=company, code__iexact=bom_item.uom)
            except UnitOfMeasure.DoesNotExist:
                continue

            required = Decimal(str(bom_item.weight_grams)) * Decimal(str(so_item.quantity))

            current = (
                Stock.objects.filter(
                    company=company, product=bom_item.raw_material, uom=uom_obj
                ).aggregate(total=Sum('quantity'))['total'] or Decimal('0')
            )
            already_reserved = (
                StockReservation.objects.filter(
                    company=company, product=bom_item.raw_material, uom=uom_obj, is_released=False
                ).aggregate(total=Sum('reserved_qty'))['total'] or Decimal('0')
            )

            available   = max(Decimal('0'), current - already_reserved)
            to_reserve  = min(available, required)
            shortfall   = required - to_reserve

            if to_reserve > 0:
                reservations_to_create.append(StockReservation(
                    company=company,
                    sales_order=sales_order,
                    sales_order_item=so_item,
                    product=bom_item.raw_material,
                    uom=uom_obj,
                    reserved_qty=to_reserve,
                    is_released=False,
                    notes=f"BOM:{bom.bom_code} / {sales_order.order_number}",
                    created_by=user,
                ))

            if shortfall > 0:
                key = (bom.supplier_id, bom_item.raw_material.id, uom_obj.id)
                if key not in shortfall_map:
                    shortfall_map[key] = {
                        'supplier': bom.supplier,
                        'product': bom_item.raw_material,
                        'uom': uom_obj,
                        'qty': Decimal('0'),
                    }
                shortfall_map[key]['qty'] += shortfall

    if reservations_to_create:
        StockReservation.objects.bulk_create(reservations_to_create)

    # Create draft POs for shortfalls that have a supplier from the BOM
    created_pos: list[str] = []
    no_supplier_shortfalls: list[dict] = []
    by_supplier: dict = defaultdict(list)

    for data in shortfall_map.values():
        if data['supplier']:
            by_supplier[data['supplier'].id].append(data)
        else:
            no_supplier_shortfalls.append({
                'product': data['product'].name,
                'uom': data['uom'].code,
                'qty': str(data['qty'].quantize(Decimal('0.0001'))),
            })

    for sup_id, items in by_supplier.items():
        supplier = items[0]['supplier']
        po_number = _gen_po_number()
        po = PurchaseOrder.objects.create(
            company=company,
            supplier=supplier,
            order_number=po_number,
            status='draft',
            source='sales_order',
            source_sales_order=sales_order,
            remarks=f"Auto-generated from {sales_order.order_number}",
            created_by=user,
        )
        for item in items:
            PurchaseOrderItem.objects.create(
                purchase_order=po,
                product=item['product'],
                quantity=item['qty'].quantize(Decimal('0.001')),
                uom=item['uom'],
                rate=Decimal('0'),
            )
        created_pos.append({'id': po.id, 'order_number': po_number})

    return {
        'reservations_created': len(reservations_to_create),
        'purchase_orders_created': created_pos,
        'shortfalls_without_supplier': no_supplier_shortfalls,
        'items_without_bom': items_without_bom,
    }


def _find_bom(company, so_item):
    from apps.bom.models import BOM
    qs = BOM.objects.filter(
        company=company, item=so_item.item, is_active=True, is_deleted=False
    )
    bom = None
    if so_item.item_variant_id:
        bom = qs.filter(item_variant=so_item.item_variant).first()
    if not bom:
        bom = qs.filter(item_variant__isnull=True).first()
    return bom


def _gen_po_number():
    from django.utils import timezone
    from apps.purchases.models import PurchaseOrder
    date_str = timezone.now().strftime('%Y%m%d')
    prefix = f'PO-{date_str}-'
    last = (
        PurchaseOrder.all_objects
        .filter(order_number__startswith=prefix)
        .order_by('-order_number')
        .values_list('order_number', flat=True)
        .first()
    )
    seq = int(last.split('-')[-1]) + 1 if last else 1
    return f'{prefix}{seq:04d}'


def preview_procurement(sales_order, company):
    """
    Dry-run: same calculation as generate_procurement but creates nothing.
    Returns a structured breakdown for the UI to show before confirming.
    """
    from apps.inventory.models import Stock, StockReservation
    from apps.product.models import UnitOfMeasure

    items = []
    items_without_bom = []

    for so_item in sales_order.items.select_related('item', 'item_variant', 'uom'):
        bom = _find_bom(company, so_item)
        if not bom:
            items_without_bom.append(so_item.item.name)
            continue

        components = []
        for bom_item in bom.bom_items.select_related('raw_material', 'raw_material__category').filter(is_deleted=False):
            try:
                uom_obj = UnitOfMeasure.objects.get(company=company, code__iexact=bom_item.uom)
                uom_not_found = False
            except UnitOfMeasure.DoesNotExist:
                uom_obj = None
                uom_not_found = True

            required = Decimal(str(bom_item.weight_grams)) * Decimal(str(so_item.quantity))

            if uom_obj:
                current = (
                    Stock.objects
                    .filter(company=company, product=bom_item.raw_material, uom=uom_obj)
                    .aggregate(total=Sum('quantity'))['total'] or Decimal('0')
                )
                already_reserved = (
                    StockReservation.objects
                    .filter(company=company, product=bom_item.raw_material, uom=uom_obj, is_released=False)
                    .aggregate(total=Sum('reserved_qty'))['total'] or Decimal('0')
                )
            else:
                current = Decimal('0')
                already_reserved = Decimal('0')

            available   = max(Decimal('0'), current - already_reserved)
            to_reserve  = min(available, required)
            shortfall   = required - to_reserve

            if shortfall == 0:
                row_status = 'available'
            elif to_reserve > 0:
                row_status = 'partial'
            else:
                row_status = 'shortfall'

            components.append({
                'product_id':      bom_item.raw_material.id,
                'product_name':    bom_item.raw_material.name,
                'product_code':    getattr(bom_item.raw_material, 'product_code', ''),
                'uom_id':          uom_obj.id if uom_obj else None,
                'uom_name':        uom_obj.name if uom_obj else bom_item.uom,
                'uom_code':        bom_item.uom,
                'required_qty':    str(required.quantize(Decimal('0.001'))),
                'current_stock':   str(current.quantize(Decimal('0.001'))),
                'so_reserved_qty': str(already_reserved.quantize(Decimal('0.001'))),
                'available_qty':   str(available.quantize(Decimal('0.001'))),
                'to_reserve_qty':  str(to_reserve.quantize(Decimal('0.001'))),
                'shortfall_qty':   str(shortfall.quantize(Decimal('0.001'))),
                'supplier_id':     bom.supplier_id,
                'supplier_name':   bom.supplier.name if bom.supplier else None,
                'status':          row_status,
                'uom_not_found':   uom_not_found,
            })

        items.append({
            'so_item_id':   so_item.id,
            'product_name': so_item.item.name,
            'quantity':     str(so_item.quantity),
            'uom_name':     so_item.uom.name if so_item.uom else '',
            'bom_code':     bom.bom_code,
            'components':   components,
        })

    already_generated = StockReservation.objects.filter(
        company=company, sales_order=sales_order, is_released=False
    ).exists()

    return {
        'sales_order': {
            'id':           sales_order.id,
            'order_number': sales_order.order_number,
            'status':       sales_order.status,
        },
        'items':             items,
        'items_without_bom': items_without_bom,
        'already_generated': already_generated,
        'can_generate':      sales_order.status == 'approved' and not already_generated,
    }


def preview_po_from_source(source_obj, source_type, company):
    """
    Dry-run: group SO/PI items by BOM.supplier without creating anything.
    Returns structured data for the preview UI.
    """
    from collections import defaultdict as _defaultdict

    items = source_obj.items.select_related('item', 'uom').all()

    by_supplier: dict = _defaultdict(list)
    items_without_bom: list[str] = []
    items_without_supplier: list[str] = []

    for line in items:
        variant_id = getattr(line, 'item_variant_id', None)
        bom = _find_bom_for_item(company, line.item_id, variant_id)
        if not bom:
            items_without_bom.append(line.item.name)
            continue
        if not bom.supplier_id:
            items_without_supplier.append(line.item.name)
            continue
        by_supplier[bom.supplier_id].append({
            'supplier_id':   bom.supplier_id,
            'supplier_name': bom.supplier.name,
            'item_id':       line.item_id,
            'item_name':     line.item.name,
            'item_code':     getattr(line.item, 'product_code', '') or '',
            'quantity':      str(Decimal(str(line.quantity)).quantize(Decimal('0.001'))),
            'uom_name':      line.uom.name if line.uom else '',
            'rate':          str(Decimal(str(line.rate or 0)).quantize(Decimal('0.01'))),
            'amount':        str((Decimal(str(line.quantity)) * Decimal(str(line.rate or 0))).quantize(Decimal('0.01'))),
        })

    supplier_groups = []
    for sup_id, entries in by_supplier.items():
        supplier_groups.append({
            'supplier_id':   entries[0]['supplier_id'],
            'supplier_name': entries[0]['supplier_name'],
            'items':         [{k: v for k, v in e.items() if k not in ('supplier_id', 'supplier_name')} for e in entries],
        })

    if source_type == 'sales_order':
        source_number = getattr(source_obj, 'order_number', '')
        customer_name = getattr(source_obj, 'customer_name', '') or ''
    else:
        source_number = getattr(source_obj, 'pi_number', '')
        customer_name = getattr(source_obj, 'customer_name', '') or ''

    return {
        'source_info': {
            'id':            source_obj.id,
            'number':        source_number,
            'type':          source_type,
            'customer_name': customer_name,
        },
        'supplier_groups':       supplier_groups,
        'items_without_bom':     items_without_bom,
        'items_without_supplier': items_without_supplier,
        'can_create':            len(supplier_groups) > 0,
    }


def _find_bom_for_item(company, item_id, item_variant_id=None):
    """BOM-ஐ தேடு — variant-specific முதலில், பிறகு base BOM."""
    from apps.bom.models import BOM
    qs = BOM.objects.filter(company=company, item_id=item_id, is_active=True, is_deleted=False)
    bom = None
    if item_variant_id:
        bom = qs.filter(item_variant_id=item_variant_id).first()
    if not bom:
        bom = qs.filter(item_variant__isnull=True).first()
    return bom


@transaction.atomic
def create_po_from_source(source_obj, source_type, company, user):
    """
    SO அல்லது PI-இலிருந்து நேரடியாக PO உருவாக்கு.
    SO/PI items (finished goods) → BOM.supplier → one draft PO per supplier.

    source_type: 'sales_order' | 'proforma_invoice'
    """
    from apps.purchases.models import PurchaseOrder, PurchaseOrderItem

    items = source_obj.items.select_related('item', 'uom').all()

    by_supplier: dict = defaultdict(list)
    items_without_bom: list[str] = []
    items_without_supplier: list[str] = []

    for line in items:
        variant_id = getattr(line, 'item_variant_id', None)
        bom = _find_bom_for_item(company, line.item_id, variant_id)
        if not bom:
            items_without_bom.append(line.item.name)
            continue
        if not bom.supplier_id:
            items_without_supplier.append(line.item.name)
            continue
        by_supplier[bom.supplier_id].append({'supplier': bom.supplier, 'line': line})

    pos_created: list[dict] = []

    if source_type == 'sales_order':
        source_label = getattr(source_obj, 'order_number', '')
    else:
        source_label = getattr(source_obj, 'pi_number', '')

    for sup_id, entries in by_supplier.items():
        supplier = entries[0]['supplier']
        po_number = _gen_po_number()

        source_kwargs: dict = {'source': source_type}
        if source_type == 'sales_order':
            source_kwargs['source_sales_order'] = source_obj
        else:
            source_kwargs['source_proforma_invoice'] = source_obj

        po = PurchaseOrder.objects.create(
            company=company,
            supplier=supplier,
            order_number=po_number,
            status='draft',
            remarks=f"Auto-generated from {source_label}",
            created_by=user,
            **source_kwargs,
        )

        for entry in entries:
            line = entry['line']
            PurchaseOrderItem.objects.create(
                purchase_order=po,
                product=line.item,
                quantity=Decimal(str(line.quantity)).quantize(Decimal('0.001')),
                uom=line.uom,
                rate=Decimal(str(line.rate or 0)).quantize(Decimal('0.01')),
            )

        pos_created.append({'id': po.id, 'order_number': po_number})

    return {
        'purchase_orders_created': pos_created,
        'items_without_bom': items_without_bom,
        'items_without_supplier': items_without_supplier,
    }


def _get_supplier_rate(company, supplier_id, product_id, quantity, uom_id, date):
    """
    Look up the active SupplierRateMaster for (supplier, product) and return
    the tier rate matching the given quantity. Returns Decimal('0') if no rate found.
    """
    from apps.supplier_rates.models import SupplierRateMaster
    from django.db.models import Q

    master = (
        SupplierRateMaster.objects
        .filter(
            company=company,
            supplier_id=supplier_id,
            product_id=product_id,
            effective_date__lte=date,
            is_deleted=False,
        )
        .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=date))
        .order_by('-effective_date')
        .first()
    )

    if not master:
        return Decimal('0')

    tier = (
        master.tiers
        .filter(from_qty__lte=quantity)
        .filter(Q(to_qty__isnull=True) | Q(to_qty__gte=quantity))
        .order_by('-from_qty')
        .first()
    )

    if not tier:
        tier = master.tiers.order_by('from_qty').first()

    return Decimal(str(tier.rate)) if tier else Decimal('0')


def preview_po_from_pi_bom(pi, company):
    """
    Dry-run: PI items → BOM raw material components → group by effective supplier.
    Supplier priority: bom_item.supplier → bom.supplier (BOM header).
    Rate is fetched from SupplierRateMaster. Returns same shape as preview_po_from_source.
    """
    from collections import defaultdict as _defaultdict
    from apps.product.models import UnitOfMeasure
    from django.utils import timezone

    today = timezone.now().date()
    items_without_bom: list[str] = []
    items_without_supplier: list[str] = []
    items_without_rate: list[str] = []
    by_supplier: dict = _defaultdict(list)

    for pi_item in pi.items.select_related('item', 'item_variant', 'uom').all():
        bom = _find_bom_for_item(company, pi_item.item_id, getattr(pi_item, 'item_variant_id', None))
        if not bom:
            items_without_bom.append(pi_item.item.name)
            continue

        for bom_item in bom.bom_items.select_related('raw_material', 'supplier').filter(is_deleted=False):
            # Supplier priority: raw-material-level supplier → BOM header supplier
            effective_supplier = bom_item.supplier or bom.supplier
            if not effective_supplier:
                items_without_supplier.append(bom_item.raw_material.name)
                continue

            supplier_source = 'item' if bom_item.supplier_id else 'bom'

            qty = Decimal(str(bom_item.weight_grams)) * Decimal(str(pi_item.quantity))
            try:
                uom_obj = UnitOfMeasure.objects.get(company=company, code__iexact=bom_item.uom)
                uom_name = uom_obj.name
                uom_id = uom_obj.id
            except UnitOfMeasure.DoesNotExist:
                uom_name = bom_item.uom
                uom_id = None

            rate = _get_supplier_rate(company, effective_supplier.id, bom_item.raw_material.id, qty, uom_id, today)
            if rate == Decimal('0'):
                items_without_rate.append(bom_item.raw_material.name)
            amount = (qty * rate).quantize(Decimal('0.01'))

            by_supplier[effective_supplier.id].append({
                'supplier_id':     effective_supplier.id,
                'supplier_name':   effective_supplier.name,
                'item_id':         bom_item.raw_material.id,
                'item_name':       bom_item.raw_material.name,
                'item_code':       getattr(bom_item.raw_material, 'product_code', '') or '',
                'quantity':        str(qty.quantize(Decimal('0.001'))),
                'uom_name':        uom_name,
                'rate':            str(rate.quantize(Decimal('0.01'))),
                'amount':          str(amount),
                'supplier_source': supplier_source,
            })

    supplier_groups = []
    for sup_id, entries in by_supplier.items():
        supplier_groups.append({
            'supplier_id':   entries[0]['supplier_id'],
            'supplier_name': entries[0]['supplier_name'],
            'items': [{k: v for k, v in e.items() if k not in ('supplier_id', 'supplier_name')} for e in entries],
        })

    return {
        'source_info': {
            'id':            pi.id,
            'number':        getattr(pi, 'pi_number', ''),
            'type':          'proforma_invoice',
            'customer_name': getattr(pi, 'customer_name', '') or '',
        },
        'supplier_groups':        supplier_groups,
        'items_without_bom':      items_without_bom,
        'items_without_supplier': items_without_supplier,
        'items_without_rate':     items_without_rate,
        'can_create':             len(supplier_groups) > 0,
    }


@transaction.atomic
def create_po_from_pi_bom(pi, company, user):
    """
    PI items → BOM raw material components → one draft PO per effective supplier.
    Supplier priority: bom_item.supplier → bom.supplier.
    Rate is fetched from SupplierRateMaster.
    """
    from apps.purchases.models import PurchaseOrder, PurchaseOrderItem
    from apps.product.models import UnitOfMeasure
    from django.utils import timezone

    today = timezone.now().date()
    items_without_bom: list[str] = []
    items_without_supplier: list[str] = []
    by_supplier: dict = defaultdict(list)

    for pi_item in pi.items.select_related('item', 'item_variant', 'uom').all():
        bom = _find_bom_for_item(company, pi_item.item_id, getattr(pi_item, 'item_variant_id', None))
        if not bom:
            items_without_bom.append(pi_item.item.name)
            continue

        for bom_item in bom.bom_items.select_related('raw_material', 'supplier').filter(is_deleted=False):
            effective_supplier = bom_item.supplier or bom.supplier
            if not effective_supplier:
                items_without_supplier.append(bom_item.raw_material.name)
                continue

            qty = Decimal(str(bom_item.weight_grams)) * Decimal(str(pi_item.quantity))
            try:
                uom_obj = UnitOfMeasure.objects.get(company=company, code__iexact=bom_item.uom)
            except UnitOfMeasure.DoesNotExist:
                continue

            rate = _get_supplier_rate(company, effective_supplier.id, bom_item.raw_material.id, qty, uom_obj.id, today)

            by_supplier[effective_supplier.id].append({
                'supplier': effective_supplier,
                'product':  bom_item.raw_material,
                'qty':      qty,
                'uom':      uom_obj,
                'rate':     rate,
            })

    pos_created: list[dict] = []
    pi_label = getattr(pi, 'pi_number', str(pi.id))

    for sup_id, entries in by_supplier.items():
        supplier = entries[0]['supplier']
        po_number = _gen_po_number()

        po = PurchaseOrder.objects.create(
            company=company,
            supplier=supplier,
            order_number=po_number,
            status='draft',
            source='proforma_invoice',
            source_proforma_invoice=pi,
            remarks=f"Auto-generated from {pi_label}",
            created_by=user,
        )

        for entry in entries:
            PurchaseOrderItem.objects.create(
                purchase_order=po,
                product=entry['product'],
                quantity=entry['qty'].quantize(Decimal('0.001')),
                uom=entry['uom'],
                rate=entry['rate'].quantize(Decimal('0.01')),
            )

        pos_created.append({'id': po.id, 'order_number': po_number})

    return {
        'purchase_orders_created': pos_created,
        'items_without_bom':       items_without_bom,
        'items_without_supplier':  items_without_supplier,
    }


def release_reservations(sales_order, user):
    """Release all active stock reservations for an SO (call on cancel)."""
    from apps.inventory.models import StockReservation
    from django.utils import timezone as tz
    StockReservation.objects.filter(
        sales_order=sales_order, is_released=False
    ).update(
        is_released=True,
        released_at=tz.now(),
        released_by=user,
    )
