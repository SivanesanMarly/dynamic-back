"""
Stock check for the lines of a Sales Order.

Request  : sales order  (+ optional list of warehouses the user wants to look at)
Response : for every line -> ordered / already planned / remaining quantity,
           stock in every warehouse, reserved quantity, available quantity,
           a suggested split (stock part / job work part) and a status label.
The user always takes the final decision; these numbers are only a help.
"""
from decimal import Decimal

from django.db.models import Sum

from apps.inventory.models import Stock, StockReservation

from ..models import JobWorkOrder

ZERO = Decimal("0")

STATUS_FULLY_PLANNED = "fully_planned"   # whole line already covered by job orders
STATUS_IN_STOCK = "in_stock"             # stock covers the whole remaining quantity
STATUS_PARTIAL = "partial"               # some stock, not enough
STATUS_NEEDS_JOB_WORK = "needs_job_work" # no usable stock


def planned_qty_for_line(sales_order_item, exclude_order_id=None):
    """Quantity of a line already covered by active (not cancelled) job work orders."""
    qs = JobWorkOrder.objects.filter(sales_order_item=sales_order_item).exclude(
        status=JobWorkOrder.STATUS_CANCELLED
    )
    if exclude_order_id:
        qs = qs.exclude(pk=exclude_order_id)
    total = ZERO
    for qty_stock, qty_job in qs.values_list("qty_from_stock", "qty_for_job_work"):
        total += (qty_stock or ZERO) + (qty_job or ZERO)
    return total


def remaining_qty_for_line(sales_order_item, exclude_order_id=None):
    remaining = (sales_order_item.quantity or ZERO) - planned_qty_for_line(
        sales_order_item, exclude_order_id
    )
    return max(ZERO, remaining)


def stock_for_product(company, product_id, uom_id, warehouse_ids=None):
    """
    Stock of one item (in one unit) in every warehouse.

    available = stock in the chosen warehouses - quantity reserved for other
    orders.  Reservations are not tied to a warehouse, so they are taken off
    the total of the chosen warehouses.
    """
    rows = (
        Stock.objects.filter(
            company=company,
            product_id=product_id,
            uom_id=uom_id,
            warehouse__is_deleted=False,
        )
        .select_related("warehouse")
        .order_by("warehouse__name")
    )

    wanted = {int(w) for w in warehouse_ids} if warehouse_ids else None
    warehouses = []
    on_hand_total = ZERO
    on_hand_selected = ZERO
    for row in rows:
        qty = row.quantity or ZERO
        selected = wanted is None or row.warehouse_id in wanted
        warehouses.append(
            {
                "warehouse": row.warehouse_id,
                "warehouse_name": row.warehouse.name,
                "warehouse_code": row.warehouse.code,
                "quantity": qty,
                "selected": selected,
            }
        )
        on_hand_total += qty
        if selected:
            on_hand_selected += qty

    reserved = (
        StockReservation.objects.filter(
            company=company, product_id=product_id, uom_id=uom_id, is_released=False
        ).aggregate(total=Sum("reserved_qty"))["total"]
        or ZERO
    )

    return {
        "on_hand_total": on_hand_total,
        "on_hand_selected": on_hand_selected,
        "reserved_qty": reserved,
        "available_qty": max(ZERO, on_hand_selected - reserved),
        "warehouses": warehouses,
    }


def available_for_item(company, sales_order_item, warehouse_ids=None):
    return stock_for_product(
        company, sales_order_item.item_id, sales_order_item.uom_id, warehouse_ids
    )["available_qty"]


def check_sales_order(company, sales_order, warehouse_ids=None):
    """Stock check for every line of a sales order."""
    lines = []
    items = sales_order.items.select_related("item", "uom").order_by("id")

    for line in items:
        stock = stock_for_product(company, line.item_id, line.uom_id, warehouse_ids)
        planned = planned_qty_for_line(line)
        remaining = max(ZERO, (line.quantity or ZERO) - planned)
        available = stock["available_qty"]

        suggested_stock = min(available, remaining)
        suggested_job = remaining - suggested_stock

        if remaining <= ZERO:
            label = STATUS_FULLY_PLANNED
        elif available >= remaining:
            label = STATUS_IN_STOCK
        elif available > ZERO:
            label = STATUS_PARTIAL
        else:
            label = STATUS_NEEDS_JOB_WORK

        existing = [
            {
                "id": jo.id,
                "order_number": jo.order_number,
                "status": jo.status,
                "qty_from_stock": jo.qty_from_stock,
                "qty_for_job_work": jo.qty_for_job_work,
            }
            for jo in JobWorkOrder.objects.filter(sales_order_item=line)
            .exclude(status=JobWorkOrder.STATUS_CANCELLED)
            .order_by("id")
        ]

        lines.append(
            {
                "sales_order_item": line.id,
                "product": line.item_id,
                "product_name": line.item.name,
                "product_code": line.item.product_code,
                "uom": line.uom_id,
                "uom_code": line.uom.code,
                "ordered_qty": line.quantity,
                "planned_qty": planned,
                "remaining_qty": remaining,
                "on_hand_total": stock["on_hand_total"],
                "on_hand_selected": stock["on_hand_selected"],
                "reserved_qty": stock["reserved_qty"],
                "available_qty": available,
                "warehouses": stock["warehouses"],
                "suggested_from_stock": suggested_stock,
                "suggested_job_work_qty": suggested_job,
                "stock_status": label,
                "job_work_orders": existing,
            }
        )

    return lines
