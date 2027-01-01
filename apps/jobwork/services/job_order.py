"""
All business rules of the job work order live here (not in the views),
so they can be reused by later phases (issue, receipt, billing ...).
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.inventory.models import StockReservation
from apps.product.models import UnitOfMeasure
from apps.sales.models import SalesOrderItem

from ..models import JobWorkCategory, JobWorkLog, JobWorkOrder, JobWorkStage
from . import stock_check

ZERO = Decimal("0")
ORDER_OPEN_SO_STATUSES = ("approved", "processing")

S = JobWorkStage
O = JobWorkOrder


# ───────────────────────────── helpers ──────────────────────────────
def log(order, action, message, user=None, stage=None):
    JobWorkLog.objects.create(
        job_order=order, stage=stage, action=action,
        message=message[:500], performed_by=user,
    )


def _lock_order(order_id):
    return (
        JobWorkOrder.objects.select_for_update()
        .select_related("sales_order", "product", "uom")
        .get(pk=order_id)
    )


def _dec(value, field, allow_none=False, min_value=None, positive=False):
    if value in (None, ""):
        if allow_none:
            return None
        raise ValidationError({field: "This field is required."})
    try:
        value = Decimal(str(value))
    except Exception:
        raise ValidationError({field: "Enter a valid number."})
    if positive and value <= ZERO:
        raise ValidationError({field: "Must be greater than zero."})
    if min_value is not None and value < min_value:
        raise ValidationError({field: f"Must be at least {min_value}."})
    return value


def _uom(company, uom_id, field="uom"):
    if not uom_id:
        return None
    uom = UnitOfMeasure.objects.filter(company=company, pk=uom_id).first()
    if not uom:
        raise ValidationError({field: "Unit not found."})
    return uom


def _check_skip_reason(reason_type, reason):
    if reason_type not in dict(S.SKIP_REASON_CHOICES):
        raise ValidationError(
            {"skip_reason_type": "Choose why this stage is skipped."}
        )
    if reason_type == S.SKIP_OTHER and not (reason or "").strip():
        raise ValidationError({"skip_reason": "Please write the reason."})


def stage_received_good(stage):
    """Total good_qty received across non-cancelled assignments on this stage."""
    from django.db.models import Sum
    from ..models import JobWorkStageReceipt

    total = (
        JobWorkStageReceipt.objects.filter(
            assignment__stage=stage,
        )
        .exclude(assignment__status="cancelled")
        .aggregate(t=Sum("good_qty"))["t"]
    )
    return total or ZERO


def prev_active_stage(stage):
    """Return the immediately preceding non-skipped stage in the same order, or None."""
    return (
        stage.job_order.stages.filter(sequence__lt=stage.sequence)
        .exclude(status=S.STATUS_SKIPPED)
        .order_by("-sequence", "-id")
        .first()
    )


def stage_available_from_prev(stage):
    """
    Maximum cumulative quantity that can be started on `stage`:
    - First non-skipped stage (or when previous stage is completed): stage.planned_qty.
    - Otherwise (previous stage still in progress with split receipts): previous stage's received good qty,
      capped at stage.planned_qty.
    """
    planned = stage.planned_qty if stage.planned_qty is not None else stage.job_order.qty_for_job_work
    prev = prev_active_stage(stage)
    if not prev or prev.status == S.STATUS_COMPLETED:
        return planned
    return min(planned, stage_received_good(prev))


# ──────────────────── stage state machine ────────────────────
def refresh_states(order):
    """
    Re-calculates which stages are Ready / Locked and the order status.

    Rule: a stage becomes Ready when:
    1. Every stage before it is Completed or Skipped, OR
    2. The immediately preceding non-skipped stage has received at least 1 good piece
       (split-batch handoff: e.g. 100 pcs finished Weaving can immediately start Dyeing).
    """
    if order.status == O.STATUS_CANCELLED:
        return order

    can_unlock_next = True
    for stage in order.stages.order_by("sequence", "id"):
        if stage.status in (S.STATUS_COMPLETED, S.STATUS_SKIPPED):
            continue
        if stage.status == S.STATUS_IN_PROGRESS:
            # Allow the next stage to unlock in parallel if this stage already has split good output
            can_unlock_next = stage_received_good(stage) > ZERO
            continue
        wanted = S.STATUS_READY if can_unlock_next else S.STATUS_LOCKED
        if stage.status != wanted:
            stage.status = wanted
            stage.save(update_fields=["status", "updated_at"])
        can_unlock_next = stage_received_good(stage) > ZERO

    stages = list(order.stages.all())
    if stages and all(s.is_done for s in stages):
        new_status = O.STATUS_COMPLETED
    elif any(s.status in (S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS) for s in stages):
        new_status = O.STATUS_IN_PROGRESS
    else:
        new_status = O.STATUS_PENDING

    if order.status != new_status:
        order.status = new_status
        order.save(update_fields=["status", "updated_at"])
    return order


# ───────────────────────────── create ──────────────────────────────
def _resolve_mode_warehouse(company, job_work_mode, warehouse_id=None, department=None):
    """
    Resolve the company warehouse for a Job Work Order.
    External Job Work orders go to Job Workers (no 'External Warehouse' concept);
    if warehouse_id is explicitly provided, validate it belongs to the company.
    Internal Job Work defaults to the department's warehouse or first active company warehouse.
    """
    from apps.inventory.models import Warehouse

    mode = (job_work_mode or O.MODE_EXTERNAL).strip().lower()
    if warehouse_id:
        wh = Warehouse.objects.filter(
            company=company, pk=warehouse_id, is_active=True, is_deleted=False
        ).first()
        if not wh:
            raise ValidationError({"warehouse": "Selected warehouse was not found or is inactive."})
        return wh

    if mode == O.MODE_EXTERNAL:
        return None

    if department and getattr(department, "warehouse_id", None):
        dept_wh = department.warehouse
        if dept_wh and dept_wh.is_active and not dept_wh.is_deleted and dept_wh.warehouse_type != Warehouse.TYPE_EXTERNAL:
            return dept_wh

    return (
        Warehouse.objects.filter(company=company, is_active=True, is_deleted=False)
        .exclude(warehouse_type=Warehouse.TYPE_EXTERNAL)
        .order_by("id")
        .first()
    )


@transaction.atomic
def create_job_order(
    company, user, *, sales_order_item_id=None, product_id=None, uom_id=None,
    qty_from_stock=0, qty_for_job_work=None,
    delivery_mode=O.DELIVERY_PARTIAL, job_work_mode=O.MODE_EXTERNAL,
    warehouse_id=None, department_id=None,
    due_date=None, remarks="", stages=None,
    order_date=None, assigned_member_ids=None,
    warehouse_member_ids=None, manager_member_ids=None,
    initial_worker_id=None, initial_job_type_id=None,
    initial_rate=None, initial_assignment_notes="",
    force_order=False, force_reason="",
):
    from django.contrib.auth import get_user_model
    from django.db.models import Sum
    from apps.inventory.models import Department, Stock
    from apps.product.models import Product
    from ..permissions import is_company_admin

    is_admin = is_company_admin(user, company)
    force_order = bool(force_order)
    force_reason = (force_reason or "").strip()

    if force_order and not is_admin:
        raise ValidationError({"force_order": "Only an admin or super admin can force-place an order."})

    job_work_mode = (job_work_mode or O.MODE_EXTERNAL).strip().lower()
    if job_work_mode not in dict(O.JOB_WORK_MODE_CHOICES):
        raise ValidationError({"job_work_mode": "Choose 'external' or 'internal' job work."})

    department = None
    if department_id:
        department = Department.objects.select_related("warehouse").filter(
            company=company, pk=department_id, is_deleted=False
        ).first()
        if not department:
            raise ValidationError({"department": "Selected department was not found for this company."})

    warehouse = _resolve_mode_warehouse(
        company, job_work_mode, warehouse_id=warehouse_id, department=department
    )

    so = None
    item = None
    product = None
    default_uom = None
    ordered_qty = ZERO
    stock_avail = ZERO
    qty_stock = _dec(qty_from_stock or 0, "qty_from_stock", min_value=ZERO)
    qty_job = _dec(qty_for_job_work, "qty_for_job_work", positive=True)

    if sales_order_item_id:
        item = (
            SalesOrderItem.objects.select_for_update()
            .select_related("sales_order", "item", "uom")
            .filter(sales_order__company=company, pk=sales_order_item_id)
            .first()
        )
        if not item:
            raise ValidationError({"sales_order_item": "Order line not found."})

        so = item.sales_order
        if so.status not in ORDER_OPEN_SO_STATUSES and not force_order:
            raise ValidationError(
                {"sales_order_item": "Job work can only be created for an approved sales order."}
            )

        remaining = stock_check.remaining_qty_for_line(item)
        if qty_stock + qty_job > remaining and not force_order:
            raise ValidationError(
                {
                    "qty_for_job_work": (
                        f"Stock part + job work part ({qty_stock + qty_job}) is more than "
                        f"the quantity still left on this line ({remaining})."
                    )
                }
            )
        product = item.item
        default_uom = item.uom
        ordered_qty = item.quantity
        stock_avail = stock_check.available_for_item(company, item)
    else:
        # Direct Force Place Order (e.g., product/stock not available — Admin places immediately)
        if not force_order or not is_admin:
            raise ValidationError(
                {"sales_order_item": "Select a sales order line, or use Admin Force Place Order."}
            )
        product = Product.objects.select_related("base_uom").filter(company=company, pk=product_id).first()
        if not product:
            raise ValidationError({"product": "Select a valid product for the force order."})
        default_uom = _uom(company, uom_id, field="uom") if uom_id else product.base_uom
        if not default_uom:
            raise ValidationError({"uom": "Unit of measure is required."})
        ordered_qty = qty_stock + qty_job
        stock_avail = (
            Stock.objects.filter(company=company, product=product, uom=default_uom)
            .aggregate(total=Sum("quantity"))["total"]
            or ZERO
        )

    if delivery_mode not in dict(O.DELIVERY_MODE_CHOICES):
        raise ValidationError({"delivery_mode": "Choose partial or full delivery."})

    # ---- stages -------------------------------------------------------
    categories = list(
        JobWorkCategory.objects.filter(company=company, is_active=True).order_by("sequence")
    )
    if not categories:
        raise ValidationError(
            "No job work categories found. Add them in Job Work Masters first."
        )
    cat_by_id = {c.id: c for c in categories}

    stage_input = {}
    for row in stages or []:
        cat_id = row.get("category")
        if cat_id not in cat_by_id:
            raise ValidationError({"stages": f"Category {cat_id} is not valid or not active."})
        if cat_id in stage_input:
            raise ValidationError({"stages": "Same category given twice."})
        stage_input[cat_id] = row

    chosen = categories if not stage_input else [
        c for c in categories if c.id in stage_input
    ]
    if not chosen:
        raise ValidationError({"stages": "Choose at least one stage."})

    prepared = []
    for cat in chosen:
        row = stage_input.get(cat.id, {})
        skip = bool(row.get("skip"))
        if skip:
            _check_skip_reason(row.get("skip_reason_type", ""), row.get("skip_reason", ""))
        planned = _dec(row.get("planned_qty"), "planned_qty", allow_none=True, positive=True)
        uom = _uom(company, row.get("uom"))
        prepared.append((cat, row, skip, planned if planned is not None else qty_job, uom or default_uom))

    if all(p[2] for p in prepared):
        raise ValidationError({"stages": "At least one stage must be done (not skipped)."})

    now = timezone.now()

    # ---- save ---------------------------------------------------------
    order = JobWorkOrder.objects.create(
        company=company,
        job_work_mode=job_work_mode,
        warehouse=warehouse,
        department=department,
        sales_order=so,
        sales_order_item=item,
        product=product,
        uom=default_uom,
        ordered_qty=ordered_qty,
        qty_from_stock=qty_stock,
        qty_for_job_work=qty_job,
        stock_available_at_creation=stock_avail,
        delivery_mode=delivery_mode,
        order_date=order_date or timezone.localdate(),
        due_date=due_date or (so.delivery_date if so else None),
        is_forced_order=force_order,
        force_reason=force_reason[:255] if force_order else "",
        forced_by=user if force_order else None,
        forced_at=now if force_order else None,
        remarks=remarks or "",
        created_by=user,
    )

    UserModel = get_user_model()
    has_explicit_alloc = (
        assigned_member_ids is not None
        or warehouse_member_ids is not None
        or manager_member_ids is not None
    )
    if has_explicit_alloc:
        if not is_admin:
            raise ValidationError({"assigned_members": "Only a super admin or admin can allocate members."})
        wh_ids = list(dict.fromkeys(int(x) for x in (warehouse_member_ids or [])))
        mgr_ids = list(dict.fromkeys(int(x) for x in (manager_member_ids or [])))
        extra_ids = list(dict.fromkeys(int(x) for x in (assigned_member_ids or [])))
        all_ids = list(dict.fromkeys(wh_ids + mgr_ids + extra_ids))

        wh_users = list(UserModel.objects.filter(pk__in=wh_ids, companies=company, is_active=True))
        mgr_users = list(UserModel.objects.filter(pk__in=mgr_ids, companies=company, is_active=True))
        all_users = list(UserModel.objects.filter(pk__in=all_ids, companies=company, is_active=True))

        order.warehouse_members.set(wh_users)
        order.manager_members.set(mgr_users)
        order.assigned_members.set(all_users)
    elif user and not is_admin:
        order.assigned_members.add(user)

    for cat, row, skip, planned, uom in prepared:
        JobWorkStage.objects.create(
            job_order=order,
            category=cat,
            sequence=cat.sequence,
            status=S.STATUS_SKIPPED if skip else S.STATUS_LOCKED,
            planned_qty=planned,
            uom=uom,
            start_date=row.get("start_date"),
            due_date=row.get("due_date"),
            notes=(row.get("notes") or "")[:255],
            skipped_by=user if skip else None,
            skipped_at=now if skip else None,
            skip_reason_type=row.get("skip_reason_type", "") if skip else "",
            skip_reason=(row.get("skip_reason") or "")[:255] if skip else "",
        )

    refresh_states(order)
    origin = f"from {so.order_number}" if so else "(Direct Force Order)"
    forced_tag = f" [FORCED ORDER: {force_reason or 'Admin override'}]" if force_order else ""
    log(
        order,
        "forced_created" if force_order else "created",
        f"Job work order created {origin} (date {order.order_date}): "
        f"{qty_job} {default_uom.code} for job work, {qty_stock} {default_uom.code} from stock.{forced_tag}",
        user,
    )

    if initial_worker_id and initial_job_type_id:
        from ..models import JobWorker, JobWorkType
        from . import operations as ops

        first_ready = order.stages.filter(status=S.STATUS_READY).order_by("sequence", "id").first()
        if first_ready:
            worker = JobWorker.objects.filter(company=company, pk=initial_worker_id, is_active=True).first()
            job_type = JobWorkType.objects.filter(company=company, pk=initial_job_type_id, is_active=True).first()
            if not worker:
                raise ValidationError({"initial_worker": "Selected job worker not found or inactive."})
            if not job_type:
                raise ValidationError({"initial_job_type": "Selected job work type not found or inactive."})
            ops.assign(
                first_ready,
                worker,
                job_type,
                first_ready.planned_qty or order.qty_for_job_work,
                initial_rate,
                user,
                due_date=first_ready.due_date or order.due_date,
                notes=initial_assignment_notes or "",
                assigned_date=order.order_date,
            )

    return order


@transaction.atomic
def allocate_members(order_id, user, member_ids=None, warehouse_member_ids=None, manager_member_ids=None):
    from django.contrib.auth import get_user_model
    from ..permissions import is_company_admin

    order = _lock_order(order_id)
    if not is_company_admin(user, order.company):
        raise ValidationError("Only a super admin or company admin can allocate members to job work.")

    UserModel = get_user_model()
    wh_ids = list(dict.fromkeys(int(x) for x in (warehouse_member_ids or [])))
    mgr_ids = list(dict.fromkeys(int(x) for x in (manager_member_ids or [])))
    extra_ids = list(dict.fromkeys(int(x) for x in (member_ids or [])))
    combined_ids = list(dict.fromkeys(wh_ids + mgr_ids + extra_ids))

    all_members = list(
        UserModel.objects.filter(pk__in=combined_ids, companies=order.company, is_active=True)
    )
    if len(all_members) != len(combined_ids):
        raise ValidationError({"member_ids": "One or more selected users do not belong to this company."})

    by_id = {u.id: u for u in all_members}
    wh_users = [by_id[i] for i in wh_ids if i in by_id]
    mgr_users = [by_id[i] for i in mgr_ids if i in by_id]

    if warehouse_member_ids is not None:
        order.warehouse_members.set(wh_users)
    if manager_member_ids is not None:
        order.manager_members.set(mgr_users)

    # Always keep assigned_members synced as union of warehouse + manager + any direct members
    if warehouse_member_ids is not None or manager_member_ids is not None:
        final_wh = set(order.warehouse_members.values_list("id", flat=True))
        final_mgr = set(order.manager_members.values_list("id", flat=True))
        final_union = final_wh | final_mgr | set(extra_ids)
        order.assigned_members.set(UserModel.objects.filter(pk__in=final_union, companies=order.company, is_active=True))
    else:
        order.assigned_members.set(all_members)

    parts = []
    wh_names = ", ".join(m.get_full_name() or m.username for m in order.warehouse_members.all())
    mgr_names = ", ".join(m.get_full_name() or m.username for m in order.manager_members.all())
    if wh_names:
        parts.append(f"Warehouse: {wh_names}")
    if mgr_names:
        parts.append(f"Managers: {mgr_names}")
    if not parts:
        all_names = ", ".join(m.get_full_name() or m.username for m in order.assigned_members.all())
        parts.append(all_names or "None (Admin only)")
    log(order, "members_allocated", "Allocated job work — " + " | ".join(parts) + ".", user)
    return order


@transaction.atomic
def update_role_status(order_id, user, *, scope=None, new_status, note=""):
    """
    Allows an allocated Warehouse member, Manager, or Company Admin to update
    the Warehouse Status or Manager Status of a Job Work Order directly from
    their login, with strict ownership checks and full activity logging.
    """
    from ..permissions import is_company_admin

    order = _lock_order(order_id)
    if order.status == O.STATUS_CANCELLED:
        raise ValidationError("Cannot update status on a cancelled job work order.")

    is_admin = is_company_admin(user, order.company)
    is_wh = order.warehouse_members.filter(pk=user.pk).exists()
    is_mgr = order.manager_members.filter(pk=user.pk).exists()
    is_assigned = order.assigned_members.filter(pk=user.pk).exists()

    if not (is_admin or is_wh or is_mgr or is_assigned):
        raise ValidationError("You are not allocated to this job work order.")

    # Auto-infer scope if caller didn't specify it
    if not scope:
        if is_wh and not is_mgr:
            scope = "warehouse"
        elif is_mgr and not is_wh:
            scope = "manager"
        else:
            raise ValidationError({"scope": "Specify 'warehouse' or 'manager' status scope."})

    if scope not in ("warehouse", "manager"):
        raise ValidationError({"scope": "Scope must be 'warehouse' or 'manager'."})

    if scope == "warehouse":
        if not (is_admin or is_wh or (is_assigned and not is_mgr)):
            raise ValidationError("Only allocated Warehouse team members or Admins can update Warehouse status.")
        valid = dict(O.WAREHOUSE_STATUS_CHOICES)
        if new_status not in valid:
            raise ValidationError({"status": f"Invalid warehouse status '{new_status}'."})
        old_label = order.get_warehouse_status_display()
        order.warehouse_status = new_status
        order.warehouse_status_note = (note or "").strip()[:255]
        order.warehouse_updated_by = user
        order.warehouse_updated_at = timezone.now()
        if order.status == O.STATUS_PENDING and new_status in (
            O.WH_STATUS_READY, O.WH_STATUS_DISPATCHED, O.WH_STATUS_PARTIAL_RECEIVED
        ):
            order.status = O.STATUS_IN_PROGRESS
        order.save(update_fields=[
            "warehouse_status", "warehouse_status_note",
            "warehouse_updated_by", "warehouse_updated_at",
            "status", "updated_at",
        ])
        new_label = valid[new_status]
        suffix = f" — {order.warehouse_status_note}" if order.warehouse_status_note else ""
        log(order, "warehouse_status", f"Warehouse status updated: {old_label} -> {new_label}{suffix}", user)
    else:
        if not (is_admin or is_mgr or (is_assigned and not is_wh)):
            raise ValidationError("Only allocated Managers or Admins can update Manager status.")
        valid = dict(O.MANAGER_STATUS_CHOICES)
        if new_status not in valid:
            raise ValidationError({"status": f"Invalid manager status '{new_status}'."})
        old_label = order.get_manager_status_display()
        order.manager_status = new_status
        order.manager_status_note = (note or "").strip()[:255]
        order.manager_updated_by = user
        order.manager_updated_at = timezone.now()
        if order.status == O.STATUS_PENDING and new_status in (
            O.MGR_STATUS_ASSIGNED, O.MGR_STATUS_IN_PROGRESS, O.MGR_STATUS_QC_PENDING
        ):
            order.status = O.STATUS_IN_PROGRESS
        order.save(update_fields=[
            "manager_status", "manager_status_note",
            "manager_updated_by", "manager_updated_at",
            "status", "updated_at",
        ])
        new_label = valid[new_status]
        suffix = f" — {order.manager_status_note}" if order.manager_status_note else ""
        log(order, "manager_status", f"Manager status updated: {old_label} -> {new_label}{suffix}", user)

    return order


# ───────────────────────────── order edit ──────────────────────────────
@transaction.atomic
def update_order(order_id, user, data):
    order = _lock_order(order_id)
    if order.is_closed:
        raise ValidationError("A completed or cancelled order cannot be changed.")

    changed = []

    if "qty_from_stock" in data or "qty_for_job_work" in data:
        if order.stages.filter(status__in=[S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS]).exists():
            raise ValidationError(
                "Quantities cannot be changed after a stage has started."
            )
        qty_stock = _dec(data.get("qty_from_stock", order.qty_from_stock), "qty_from_stock", min_value=ZERO)
        qty_job = _dec(data.get("qty_for_job_work", order.qty_for_job_work), "qty_for_job_work", positive=True)
        if order.sales_order_item_id and not order.is_forced_order:
            remaining = stock_check.remaining_qty_for_line(order.sales_order_item, exclude_order_id=order.pk)
            if qty_stock + qty_job > remaining:
                raise ValidationError(
                    {"qty_for_job_work": f"Only {remaining} is left on this order line."}
                )
        if (qty_stock, qty_job) != (order.qty_from_stock, order.qty_for_job_work):
            changed.append(
                f"quantity: stock {order.qty_from_stock}->{qty_stock}, "
                f"job work {order.qty_for_job_work}->{qty_job}"
            )
        order.qty_from_stock, order.qty_for_job_work = qty_stock, qty_job

    if "delivery_mode" in data:
        if data["delivery_mode"] not in dict(O.DELIVERY_MODE_CHOICES):
            raise ValidationError({"delivery_mode": "Choose partial or full delivery."})
        if data["delivery_mode"] != order.delivery_mode:
            changed.append(f"delivery mode -> {data['delivery_mode']}")
        order.delivery_mode = data["delivery_mode"]

    if "warehouse" in data:
        wh = _resolve_mode_warehouse(order.company, order.job_work_mode, warehouse_id=data.get("warehouse"))
        if wh != order.warehouse:
            changed.append(f"warehouse -> {wh.code if wh else 'None'}")
        order.warehouse = wh
    if "order_date" in data and data["order_date"]:
        order.order_date = data["order_date"]
        changed.append(f"order date -> {data['order_date']}")
    if "due_date" in data:
        order.due_date = data["due_date"]
        changed.append("due date")
    if "remarks" in data:
        order.remarks = data["remarks"] or ""
        changed.append("remarks")

    order.updated_by = user
    order.save()
    if changed:
        log(order, "updated", "Order updated: " + "; ".join(changed), user)
    return order


@transaction.atomic
def cancel_order(order_id, user, reason=""):
    order = _lock_order(order_id)
    if order.status == O.STATUS_CANCELLED:
        raise ValidationError("This order is already cancelled.")
    if order.status == O.STATUS_COMPLETED:
        raise ValidationError("A completed order cannot be cancelled.")
    if order.stages.filter(status__in=[S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS]).exists():
        raise ValidationError(
            "Work has already started on this order. "
            "Reopen or finish the started stages before cancelling."
        )
    order.status = O.STATUS_CANCELLED
    order.cancelled_by = user
    order.cancelled_at = timezone.now()
    order.cancel_reason = (reason or "")[:255]
    order.save()
    log(order, "cancelled", f"Order cancelled. {reason or ''}".strip(), user)
    return order


# ───────────────────────────── stage actions ──────────────────────────────
def _stage_and_order(stage_id):
    stage = JobWorkStage.objects.select_related("category").get(pk=stage_id)
    order = _lock_order(stage.job_order_id)
    stage.refresh_from_db()
    if order.status == O.STATUS_CANCELLED:
        raise ValidationError("This job work order is cancelled.")
    return stage, order


@transaction.atomic
def update_stage(stage_id, user, data):
    stage, order = _stage_and_order(stage_id)
    if stage.is_done:
        raise ValidationError("A completed or skipped stage cannot be edited.")

    changes = []
    if "planned_qty" in data:
        new_qty = _dec(data["planned_qty"], "planned_qty", allow_none=True, positive=True)
        if new_qty != stage.planned_qty:
            changes.append(f"planned qty {stage.planned_qty}->{new_qty}")
        stage.planned_qty = new_qty
    if "uom" in data:
        uom = _uom(order.company, data["uom"])
        stage.uom = uom
        changes.append("unit")
    if "start_date" in data:
        stage.start_date = data["start_date"]
        changes.append("start date")
    if "due_date" in data:
        stage.due_date = data["due_date"]
        changes.append("due date")
    if "notes" in data:
        stage.notes = (data["notes"] or "")[:255]
        changes.append("notes")

    stage.save()
    if changes:
        log(order, "stage_updated", f"{stage.category.name} updated: " + "; ".join(changes), user, stage)
    return order


@transaction.atomic
def confirm_stage(stage_id, user, completed_qty=None, remarks=""):
    stage, order = _stage_and_order(stage_id)

    if stage.status == S.STATUS_LOCKED:
        raise ValidationError(
            "The stage before this one must be finished (or skipped) first."
        )
    if stage.status == S.STATUS_COMPLETED:
        raise ValidationError("This stage is already confirmed.")
    if stage.status == S.STATUS_SKIPPED:
        raise ValidationError("This stage was skipped. Undo the skip first.")

    # Once work has been allocated externally, confirmation is only allowed
    # after every worker allocation is fully received.  This preserves the
    # client-required explicit confirmation gate between process stages.
    assignments = list(stage.assignments.exclude(status="cancelled"))
    if assignments and any(a.status != "received" for a in assignments):
        raise ValidationError("Receive all assigned worker quantities before confirming this stage.")

    qty = _dec(completed_qty, "completed_qty", allow_none=True, min_value=ZERO)

    stage.status = S.STATUS_COMPLETED
    stage.completed_by = user
    stage.completed_at = timezone.now()
    stage.completed_qty = qty
    stage.completion_remarks = (remarks or "")[:255]
    if not stage.started_at:
        stage.started_at = stage.completed_at
    stage.save()

    refresh_states(order)
    log(order, "stage_confirmed", f"{stage.category.name} confirmed as finished.", user, stage)
    return order


@transaction.atomic
def reopen_stage(stage_id, user, reason=""):
    stage, order = _stage_and_order(stage_id)
    if stage.status != S.STATUS_COMPLETED:
        raise ValidationError("Only a completed stage can be reopened.")
    later_started = order.stages.filter(
        sequence__gt=stage.sequence,
        status__in=[S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS],
    ).exists()
    if later_started:
        raise ValidationError(
            "A later stage is already started or finished. Reopen that stage first."
        )

    stage.status = S.STATUS_READY
    stage.completed_by = None
    stage.completed_at = None
    stage.completed_qty = None
    stage.completion_remarks = ""
    stage.save()

    refresh_states(order)
    log(order, "stage_reopened", f"{stage.category.name} reopened. {reason or ''}".strip(), user, stage)
    return order


@transaction.atomic
def skip_stage(stage_id, user, reason_type, reason=""):
    stage, order = _stage_and_order(stage_id)
    if stage.status in (S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS):
        raise ValidationError("A stage that has started or finished cannot be skipped.")
    if stage.status == S.STATUS_SKIPPED:
        raise ValidationError("This stage is already skipped.")

    _check_skip_reason(reason_type, reason)

    others_left = order.stages.exclude(pk=stage.pk).exclude(status=S.STATUS_SKIPPED).exists()
    if not others_left:
        raise ValidationError("At least one stage must remain. You cannot skip every stage.")

    stage.status = S.STATUS_SKIPPED
    stage.skipped_by = user
    stage.skipped_at = timezone.now()
    stage.skip_reason_type = reason_type
    stage.skip_reason = (reason or "")[:255]
    stage.save()

    refresh_states(order)
    log(
        order, "stage_skipped",
        f"{stage.category.name} skipped ({stage.get_skip_reason_type_display()}). {reason or ''}".strip(),
        user, stage,
    )
    return order


@transaction.atomic
def unskip_stage(stage_id, user):
    stage, order = _stage_and_order(stage_id)
    if stage.status != S.STATUS_SKIPPED:
        raise ValidationError("This stage is not skipped.")
    later_started = order.stages.filter(
        sequence__gt=stage.sequence,
        status__in=[S.STATUS_COMPLETED, S.STATUS_IN_PROGRESS],
    ).exists()
    if later_started:
        raise ValidationError(
            "A later stage is already started or finished, so this skip cannot be undone."
        )

    stage.status = S.STATUS_LOCKED
    stage.skipped_by = None
    stage.skipped_at = None
    stage.skip_reason_type = ""
    stage.skip_reason = ""
    stage.save()

    refresh_states(order)
    log(order, "stage_unskipped", f"Skip undone for {stage.category.name}.", user, stage)
    return order


# ───────────────────────── raw material reservations ──────────────────────────
def active_reservations(order):
    """Reservations (made by 'Generate Procurement') on this order line."""
    if not order.sales_order_item_id:
        return StockReservation.objects.none()
    return StockReservation.objects.filter(
        company=order.company, sales_order_item=order.sales_order_item
    ).select_related("product", "uom").order_by("is_released", "id")


@transaction.atomic
def release_reservations(order_id, user, reservation_ids=None):
    order = _lock_order(order_id)
    if not order.sales_order_item_id:
        raise ValidationError("There is no active reservation to release for this order.")
    qs = StockReservation.objects.filter(
        company=order.company,
        sales_order_item=order.sales_order_item,
        is_released=False,
    )
    if reservation_ids:
        qs = qs.filter(pk__in=reservation_ids)

    count = qs.count()
    if count == 0:
        raise ValidationError("There is no active reservation to release for this order line.")

    qs.update(is_released=True, released_at=timezone.now(), released_by=user)
    log(order, "reservation_released", f"Released {count} raw material reservation(s).", user)
    return order, count


# ──────────────────── mid-way Internal <-> External migration ────────────────────
@transaction.atomic
def migrate_job_work_mode(
    order_id,
    user,
    *,
    target_mode,
    migration_type="switch",
    migrate_qty=None,
    warehouse_id=None,
    department_id=None,
    reason="",
):
    """
    Mid-way migration between Internal Job Work and External Job Work (both directions):
    - migration_type="switch": switches this order in-place to target_mode; all completed
      stages and history stay intact while remaining stages continue in the new mode.
    - migration_type="split": splits off `migrate_qty` (e.g. half the remaining order) into
      a linked new JobWorkOrder in `target_mode`. Already-completed stages are automatically
      marked 'Already finished' on the new order so work resumes from the exact mid-way stage.
    """
    from apps.inventory.models import Department

    order = _lock_order(order_id)
    if order.is_closed:
        raise ValidationError("A completed or cancelled job work order cannot be migrated.")

    target_mode = (target_mode or "").strip().lower()
    valid_modes = dict(O.JOB_WORK_MODE_CHOICES)
    if target_mode not in valid_modes:
        raise ValidationError({"target_mode": "Choose 'external' or 'internal' job work."})
    if target_mode == order.job_work_mode:
        raise ValidationError(
            {"target_mode": f"This order is already in {valid_modes[target_mode]} mode."}
        )

    migration_type = (migration_type or "switch").strip().lower()
    if migration_type not in ("switch", "split"):
        raise ValidationError({"migration_type": "Choose 'switch' or 'split'."})

    department = None
    if target_mode == O.MODE_INTERNAL and department_id:
        department = Department.objects.select_related("warehouse").filter(
            company=order.company, pk=department_id, is_deleted=False
        ).first()
        if not department:
            raise ValidationError(
                {"department": "Selected department was not found for this company."}
            )

    target_warehouse = _resolve_mode_warehouse(
        order.company, target_mode, warehouse_id=warehouse_id, department=department
    )

    old_mode = order.job_work_mode
    old_label = valid_modes[old_mode]
    new_label = valid_modes[target_mode]
    reason_clean = (reason or "").strip()[:255]
    now = timezone.now()

    wh_note = f" (Warehouse: {target_warehouse.code} – {target_warehouse.name})" if target_warehouse else ""
    dept_note = f" (Dept: {department.name})" if department else ""
    reason_note = f" — Reason: {reason_clean}" if reason_clean else ""

    if migration_type == "switch":
        order.migrated_from_mode = old_mode
        order.job_work_mode = target_mode
        order.warehouse = target_warehouse
        order.department = department if target_mode == O.MODE_INTERNAL else None
        order.migrated_at = now
        order.migrated_by = user
        order.migration_reason = reason_clean
        order.save(
            update_fields=[
                "migrated_from_mode", "job_work_mode", "warehouse", "department",
                "migrated_at", "migrated_by", "migration_reason", "updated_at",
            ]
        )
        log(
            order,
            "mode_migrated",
            f"Migrated mid-way from {old_label} to {new_label}{wh_note}{dept_note}.{reason_note}",
            user,
        )
        return order, None

    # ---- split: migrate partial / half quantity into a linked order ----
    qty_to_move = _dec(migrate_qty, "migrate_qty", positive=True)
    old_qty = order.qty_for_job_work
    if qty_to_move >= old_qty:
        raise ValidationError(
            {
                "migrate_qty": (
                    f"To move all {old_qty} {order.uom.code}, use 'Switch Entire Remaining Order'. "
                    f"Split quantity must be less than {old_qty}."
                )
            }
        )

    stages = list(order.stages.select_related("category", "uom").order_by("sequence", "id"))
    unfinished = [st for st in stages if not st.is_done]
    if not unfinished:
        raise ValidationError("All stages are already finished; nothing left to split-migrate.")

    remaining_qty = (old_qty - qty_to_move).quantize(Decimal("0.0001"))
    ratio_keep = remaining_qty / old_qty
    ratio_move = qty_to_move / old_qty

    # 1. Update original order's remaining quantity & unfinished stages
    order.qty_for_job_work = remaining_qty
    order.migrated_at = now
    order.migrated_by = user
    if reason_clean:
        order.migration_reason = reason_clean
    order.save(
        update_fields=[
            "qty_for_job_work", "migrated_at", "migrated_by",
            "migration_reason", "updated_at",
        ]
    )

    for st in unfinished:
        if st.planned_qty is not None:
            if st.uom_id == order.uom_id:
                new_planned = st.planned_qty - qty_to_move
            else:
                new_planned = (st.planned_qty * ratio_keep).quantize(Decimal("0.0001"))
            floor_qty = max(st.completed_qty or ZERO, Decimal("0.0001"))
            st.planned_qty = max(new_planned, floor_qty)
            st.save(update_fields=["planned_qty", "updated_at"])

    # 2. Create linked child order in the target mode with its matching Internal/External warehouse
    child = JobWorkOrder.objects.create(
        company=order.company,
        job_work_mode=target_mode,
        warehouse=target_warehouse,
        department=department if target_mode == O.MODE_INTERNAL else None,
        sales_order=order.sales_order,
        sales_order_item=order.sales_order_item,
        product=order.product,
        uom=order.uom,
        ordered_qty=order.ordered_qty,
        qty_from_stock=ZERO,
        qty_for_job_work=qty_to_move,
        stock_available_at_creation=order.stock_available_at_creation,
        delivery_mode=order.delivery_mode,
        order_date=timezone.localdate(),
        due_date=order.due_date,
        is_forced_order=order.is_forced_order,
        force_reason=order.force_reason,
        forced_by=order.forced_by,
        forced_at=order.forced_at,
        migrated_from_order=order,
        migrated_from_mode=old_mode,
        migrated_at=now,
        migrated_by=user,
        migration_reason=reason_clean,
        remarks=order.remarks,
        created_by=user,
    )

    # Keep the same allocated team members synced onto the migrated order
    child.assigned_members.set(order.assigned_members.all())
    child.warehouse_members.set(order.warehouse_members.all())
    child.manager_members.set(order.manager_members.all())

    # 3. Mirror stages onto child — completed stages carry over as 'Already finished'
    for st in stages:
        if st.status == S.STATUS_COMPLETED:
            JobWorkStage.objects.create(
                job_order=child,
                category=st.category,
                sequence=st.sequence,
                status=S.STATUS_SKIPPED,
                planned_qty=qty_to_move if st.uom_id == order.uom_id else st.planned_qty,
                uom=st.uom,
                start_date=st.start_date,
                due_date=st.due_date,
                skipped_by=user,
                skipped_at=now,
                skip_reason_type=S.SKIP_ALREADY_DONE,
                skip_reason=f"Completed in {order.order_number} ({old_label}) before mid-way migration."[:255],
            )
        elif st.status == S.STATUS_SKIPPED:
            JobWorkStage.objects.create(
                job_order=child,
                category=st.category,
                sequence=st.sequence,
                status=S.STATUS_SKIPPED,
                planned_qty=qty_to_move if st.uom_id == order.uom_id else st.planned_qty,
                uom=st.uom,
                start_date=st.start_date,
                due_date=st.due_date,
                skipped_by=user,
                skipped_at=now,
                skip_reason_type=st.skip_reason_type or S.SKIP_NOT_REQUIRED,
                skip_reason=st.skip_reason,
            )
        else:
            if st.planned_qty is not None and st.uom_id != order.uom_id:
                child_planned = max(
                    (st.planned_qty * ratio_move).quantize(Decimal("0.0001")),
                    Decimal("0.0001"),
                )
            else:
                child_planned = qty_to_move
            JobWorkStage.objects.create(
                job_order=child,
                category=st.category,
                sequence=st.sequence,
                status=S.STATUS_LOCKED,
                planned_qty=child_planned,
                uom=st.uom or order.uom,
                start_date=st.start_date,
                due_date=st.due_date,
                notes=st.notes,
            )

    refresh_states(child)

    log(
        order,
        "mode_migrated",
        f"Split & migrated {qty_to_move} {order.uom.code} mid-way from {old_label} to {new_label} "
        f"as {child.order_number}{wh_note}{dept_note} (remaining on this order: {remaining_qty} {order.uom.code}).{reason_note}",
        user,
    )
    log(
        child,
        "mode_migrated",
        f"Created via mid-way migration from {order.order_number} ({old_label} -> {new_label}{wh_note}{dept_note}) "
        f"for {qty_to_move} {order.uom.code}.{reason_note}",
        user,
    )
    return order, child

