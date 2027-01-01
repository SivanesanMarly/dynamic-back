"""Posting & analytics services for the operational job-work flow.

All stock and financial state transitions are atomic, lock parent rows with
select_for_update(), and prevent duplicate shortage deductions across partial
receipts.
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounting.services import auto_assign_financial_year
from apps.bom.models import BOM
from apps.delivery.models import JobWorkChallan
from apps.inventory.models import Stock, StockLedgerEntry
from ..models import (
    ItemRollSpec,
    JobWorkAssignment,
    JobWorkBill,
    JobWorkBillLine,
    JobWorkCategory,
    JobWorkIssue,
    JobWorkIssueLine,
    JobWorkJobSheet,
    JobWorkJobSheetLine,
    JobWorkOrder,
    JobWorkPayment,
    JobWorkPaymentTerm,
    JobWorkShortage,
    JobWorkStage,
    JobWorkStageReceipt,
    JobWorker,
    JobWorkerRate,
)
from .job_order import log, refresh_states

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def _decimal(value, field, positive=False):
    if value in (None, ""):
        if positive:
            raise ValidationError({field: "This field is required."})
        return ZERO
    try:
        value = Decimal(str(value))
    except Exception as exc:
        raise ValidationError({field: "Enter a valid number."}) from exc
    if positive and value <= ZERO:
        raise ValidationError({field: "Must be greater than zero."})
    if value < ZERO:
        raise ValidationError({field: "Cannot be negative."})
    return value


def _effective_rate(company, worker, job_type):
    today = timezone.localdate()
    rate_obj = (
        JobWorkerRate.objects.filter(
            company=company,
            worker=worker,
            job_type=job_type,
            is_active=True,
            effective_date__lte=today,
        )
        .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=today))
        .order_by("-effective_date")
        .first()
    )
    return rate_obj.rate if rate_obj else job_type.default_rate


@transaction.atomic
def assign(stage, worker, job_type, qty, rate, user, due_date=None, notes="", assigned_date=None):
    stage = (
        JobWorkStage.objects.select_for_update()
        .select_related("job_order", "category")
        .get(pk=stage.pk)
    )
    qty = _decimal(qty, "assigned_qty", positive=True)
    if rate in (None, ""):
        rate = _effective_rate(stage.job_order.company, worker, job_type)
    else:
        rate = _decimal(rate, "rate")

    if stage.job_order.is_closed:
        raise ValidationError("Cannot assign work on a completed or cancelled order.")
    if stage.status not in ("ready", "in_progress"):
        raise ValidationError("Only the currently ready or in-progress stage can be assigned.")
    if worker.company_id != stage.job_order.company_id or job_type.company_id != stage.job_order.company_id:
        raise ValidationError("Worker and work type must belong to this company.")
    if job_type.category_id != stage.category_id or not worker.categories.filter(pk=stage.category_id).exists():
        raise ValidationError("This worker/type cannot perform this stage.")
    from .job_order import prev_active_stage, stage_available_from_prev

    planned = stage.planned_qty if stage.planned_qty is not None else stage.job_order.qty_for_job_work
    max_allowed = stage_available_from_prev(stage)
    assigned = (
        stage.assignments.exclude(status="cancelled").aggregate(total=Sum("assigned_qty"))["total"]
        or ZERO
    )
    if assigned + qty > max_allowed:
        remaining = max(ZERO, max_allowed - assigned)
        prev = prev_active_stage(stage)
        if prev and prev.status != JobWorkStage.STATUS_COMPLETED:
            raise ValidationError(
                {
                    "assigned_qty": (
                        f"Only {max_allowed} received from {prev.category.name} so far "
                        f"({remaining} remaining to pass to {stage.category.name})."
                    )
                }
            )
        raise ValidationError(
            {"assigned_qty": f"Assignments cannot exceed planned quantity ({remaining} remaining)."}
        )

    eff_assigned_date = assigned_date or timezone.localdate()
    row = JobWorkAssignment.objects.create(
        stage=stage,
        worker=worker,
        job_type=job_type,
        assigned_qty=qty,
        rate=rate,
        assigned_date=eff_assigned_date,
        due_date=due_date or stage.due_date,
        notes=(notes or "")[:255],
    )
    if stage.status == "ready":
        stage.status = "in_progress"
        if not stage.started_at:
            stage.started_at = timezone.now()
        if not stage.start_date:
            stage.start_date = eff_assigned_date
        stage.save(update_fields=["status", "started_at", "start_date", "updated_at"])
        refresh_states(stage.job_order)

    order = stage.job_order
    if order.manager_status == JobWorkOrder.MGR_STATUS_NOT_STARTED:
        order.manager_status = JobWorkOrder.MGR_STATUS_ASSIGNED
        order.manager_updated_by = user
        order.manager_updated_at = timezone.now()
        order.save(update_fields=["manager_status", "manager_updated_by", "manager_updated_at", "updated_at"])

    log(
        stage.job_order,
        "worker_assigned",
        f"{qty} assigned to {worker.name} ({job_type.name} @ ₹{rate}) on {eff_assigned_date}.",
        user,
        stage,
    )
    return row


@transaction.atomic
def cancel_assignment(company, assignment_id, user, reason=""):
    assignment = (
        JobWorkAssignment.objects.select_for_update()
        .select_related("stage__job_order", "stage__category", "worker")
        .filter(stage__job_order__company=company, pk=assignment_id)
        .first()
    )
    if not assignment:
        raise ValidationError("Assignment not found.")
    if assignment.status == JobWorkAssignment.STATUS_CANCELLED:
        raise ValidationError("Assignment is already cancelled.")
    if assignment.status == JobWorkAssignment.STATUS_RECEIVED:
        raise ValidationError("A fully received assignment cannot be cancelled.")
    if assignment.issues.exists():
        raise ValidationError("Cannot cancel an assignment that already has material issues posted.")
    if assignment.receipts.exists():
        raise ValidationError("Cannot cancel an assignment that already has receipts recorded.")

    assignment.status = JobWorkAssignment.STATUS_CANCELLED
    assignment.cancelled_at = timezone.now()
    assignment.cancel_reason = (reason or "")[:255]
    assignment.save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])

    stage = assignment.stage
    if stage.status == JobWorkStage.STATUS_IN_PROGRESS and not stage.assignments.exclude(
        status=JobWorkAssignment.STATUS_CANCELLED
    ).exists():
        stage.status = JobWorkStage.STATUS_READY
        stage.save(update_fields=["status", "updated_at"])
        refresh_states(stage.job_order)

    log(
        stage.job_order,
        "assignment_cancelled",
        f"Assignment #{assignment.id} ({assignment.worker.name}) cancelled. {reason or ''}".strip(),
        user,
        stage,
    )
    return assignment


@transaction.atomic
def ensure_external_stage_assignment(stage_id, user, qty=None):
    """
    Prepares a stage for direct material issue / next-stage handoff:
    - If `qty` is omitted and the stage already has an active assignment with nothing new to hand off,
      returns the existing assignment.
    - If the previous stage has newly received split-batch pieces (e.g. 100 pcs finished Weaving),
      creates a split assignment for those 100 pcs on the next stage (e.g. Dyeing) immediately!
    """
    from ..models import JobWorkType
    from .job_order import stage_available_from_prev

    stage = (
        JobWorkStage.objects.select_for_update()
        .select_related("job_order__warehouse", "job_order__uom", "category", "uom")
        .get(pk=stage_id)
    )
    order = stage.job_order
    if order.status == JobWorkOrder.STATUS_CANCELLED:
        raise ValidationError("Cannot issue materials on a cancelled job work order.")
    if stage.status not in (JobWorkStage.STATUS_READY, JobWorkStage.STATUS_IN_PROGRESS):
        raise ValidationError(f"Stage '{stage.category.name}' is not active.")

    already_assigned = (
        stage.assignments.exclude(status=JobWorkAssignment.STATUS_CANCELLED).aggregate(total=Sum("assigned_qty"))[
            "total"
        ]
        or ZERO
    )
    max_available = stage_available_from_prev(stage)
    ready_to_start = max(ZERO, max_available - already_assigned)

    if qty not in (None, ""):
        requested_qty = _decimal(qty, "qty", positive=True)
        if requested_qty > ready_to_start:
            raise ValidationError(
                {"qty": f"Only {ready_to_start} ready to pass to '{stage.category.name}' right now."}
            )
        target_qty = requested_qty
    else:
        if already_assigned > ZERO and ready_to_start <= ZERO:
            existing = (
                stage.assignments.select_related("worker", "job_type__uom", "stage__category", "stage__job_order")
                .exclude(status=JobWorkAssignment.STATUS_CANCELLED)
                .order_by("-id")
                .first()
            )
            if existing:
                return existing
        target_qty = ready_to_start if ready_to_start > ZERO else (stage.planned_qty or order.qty_for_job_work)

    company = order.company
    worker = (
        JobWorker.objects.filter(
            company=company, is_active=True, is_deleted=False, categories=stage.category
        )
        .order_by("id")
        .first()
        or JobWorker.objects.filter(company=company, is_active=True, is_deleted=False)
        .order_by("id")
        .first()
    )
    if not worker:
        worker = JobWorker.objects.create(
            company=company,
            name="Default Job Worker",
            phone="0000000000",
            created_by=user,
        )
    if not worker.categories.filter(pk=stage.category_id).exists():
        worker.categories.add(stage.category)

    uom_id = stage.uom_id or order.uom_id
    jtype = (
        JobWorkType.objects.filter(company=company, category=stage.category, is_active=True, is_deleted=False, uom_id=uom_id)
        .order_by("id")
        .first()
        or JobWorkType.objects.filter(company=company, category=stage.category, is_active=True, is_deleted=False)
        .order_by("id")
        .first()
    )
    if not jtype:
        jtype = JobWorkType.objects.create(
            company=company,
            category=stage.category,
            name=f"{stage.category.name} Job Work",
            code=f"JW-{stage.category.code[:16]}-AUTO",
            uom_id=uom_id,
            default_rate=ZERO,
            created_by=user,
        )

    return assign(
        stage,
        worker,
        jtype,
        target_qty,
        None,
        user,
        due_date=stage.due_date or order.due_date,
        notes=f"Split handoff ({target_qty}) to {stage.category.name}",
    )


@transaction.atomic
def issue(
    company,
    assignment,
    warehouse,
    lines,
    user,
    issue_date,
    remarks="",
    *,
    expected_return_date=None,
    transport_name="",
    lr_number="",
    vehicle_number="",
    driver_name="",
    delivery_challan=None,
    force_issue=False,
    force_reason="",
    defer_inventory_update=False,
):
    from ..permissions import is_company_admin

    assignment = (
        JobWorkAssignment.objects.select_for_update()
        .select_related("stage__job_order", "stage__category", "worker")
        .get(pk=assignment.pk)
    )
    if assignment.stage.job_order.company_id != company.id or assignment.status == "cancelled":
        raise ValidationError("Invalid or cancelled assignment.")
    if not lines:
        raise ValidationError({"lines": "Add at least one raw material line to issue."})
    if delivery_challan and delivery_challan.company_id != company.id:
        raise ValidationError({"delivery_challan": "Selected delivery challan belongs to another company."})

    force_issue = bool(force_issue)
    defer_inventory_update = bool(defer_inventory_update)
    force_reason = (force_reason or "").strip()
    if force_issue and not is_company_admin(user, company):
        raise ValidationError({"force_issue": "Only an admin or super admin can force-issue when stock is unavailable."})

    # Validate & normalize lines before locking stock (ordered deterministically to avoid deadlocks).
    normalized = []
    for row in lines:
        qty = _decimal(row["qty"], "qty", positive=True)
        normalized.append(
            {
                "product": row["product"],
                "uom": row["uom"],
                "qty": qty,
                "rolls_issued": _decimal(row.get("rolls_issued", 0), "rolls_issued"),
                "pullers_issued": _decimal(row.get("pullers_issued", 0), "pullers_issued"),
                "deduction_rate": _decimal(row.get("deduction_rate", 0), "deduction_rate"),
            }
        )
    normalized.sort(key=lambda r: (r["product"].id, r["uom"].id))

    issue_obj = JobWorkIssue.objects.create(
        company=company,
        assignment=assignment,
        warehouse=warehouse,
        issue_date=issue_date,
        expected_return_date=expected_return_date,
        transport_name=(transport_name or "")[:120],
        lr_number=(lr_number or "")[:60],
        vehicle_number=(vehicle_number or "")[:40],
        driver_name=(driver_name or "")[:120],
        delivery_challan=delivery_challan,
        remarks=remarks or "",
        is_forced=False,
        force_reason=force_reason[:255] if force_issue else "",
        forced_by=user if force_issue else None,
        posted_by=user,
        defer_inventory_update=defer_inventory_update,
    )
    any_forced_shortage = False
    shortage_notes = []
    for row in normalized:
        if defer_inventory_update:
            # Deferred inventory mode: hold stock deduction until challan return / GRN reconciliation.
            JobWorkIssueLine.objects.create(issue=issue_obj, shortage_qty=ZERO, **row)
            continue
        stock = (
            Stock.objects.select_for_update()
            .filter(
                company=company,
                warehouse=warehouse,
                product=row["product"],
                uom=row["uom"],
            )
            .first()
        )
        avail = stock.quantity if stock else ZERO
        if not stock or avail < row["qty"]:
            if not force_issue:
                raise ValidationError(
                    {
                        "lines": (
                            f"Insufficient stock for {row['product'].name} in {warehouse.name} "
                            f"(available: {avail}, requested: {row['qty']})."
                        )
                    }
                )
            any_forced_shortage = True
            deduct = min(avail, row["qty"]) if avail > ZERO else ZERO
            shortage = row["qty"] - deduct
            if deduct > ZERO and stock:
                Stock.objects.filter(pk=stock.pk).update(quantity=F("quantity") - deduct)
                StockLedgerEntry.objects.create(
                    company=company,
                    product=row["product"],
                    warehouse=warehouse,
                    uom=row["uom"],
                    quantity_out=deduct,
                    transaction_type="CONSUMPTION",
                    reference=f"Job work forced issue {issue_obj.issue_number}",
                    transaction_date=issue_date,
                    created_by=user,
                )
            JobWorkIssueLine.objects.create(issue=issue_obj, shortage_qty=shortage, **row)
            shortage_notes.append(f"{row['product'].name} (short {shortage} {row['uom'].code})")
        else:
            Stock.objects.filter(pk=stock.pk).update(quantity=F("quantity") - row["qty"])
            JobWorkIssueLine.objects.create(issue=issue_obj, shortage_qty=ZERO, **row)
            StockLedgerEntry.objects.create(
                company=company,
                product=row["product"],
                warehouse=warehouse,
                uom=row["uom"],
                quantity_out=row["qty"],
                transaction_type="CONSUMPTION",
                reference=f"Job work issue {issue_obj.issue_number}",
                transaction_date=issue_date,
                created_by=user,
            )

    issue_obj.is_forced = force_issue or any_forced_shortage
    issue_obj.posted_at = timezone.now()
    issue_obj.save(update_fields=["is_forced", "posted_at"])

    # Auto-update Warehouse status on the Job Work Order
    order = assignment.stage.job_order
    if order.warehouse_status in (JobWorkOrder.WH_STATUS_PENDING, JobWorkOrder.WH_STATUS_READY):
        order.warehouse_status = JobWorkOrder.WH_STATUS_DISPATCHED
        order.warehouse_updated_by = user
        order.warehouse_updated_at = timezone.now()
        order.save(update_fields=["warehouse_status", "warehouse_updated_by", "warehouse_updated_at", "updated_at"])

    # Keep reverse link on linked legacy Delivery JobWorkChallan if not already set.
    if delivery_challan and not delivery_challan.job_work_order_id:
        JobWorkChallan.all_objects.filter(pk=delivery_challan.pk).update(
            job_work_order=assignment.stage.job_order,
            job_work_assignment=assignment,
        )

    if issue_obj.is_forced:
        short_str = f" Shortage: {', '.join(shortage_notes)}." if shortage_notes else ""
        reason_str = f" Reason: {force_reason}." if force_reason else ""
        log(
            assignment.stage.job_order,
            "forced_issue",
            f"{issue_obj.issue_number} FORCE-ISSUED ({len(normalized)} line(s)) to {assignment.worker.name}.{short_str}{reason_str}",
            user,
            assignment.stage,
        )
    else:
        log(
            assignment.stage.job_order,
            "material_issued",
            f"{issue_obj.issue_number} issued ({len(normalized)} line(s)) to {assignment.worker.name}.",
            user,
            assignment.stage,
        )
    return issue_obj


def _reconcile_assignment_shortages(assignment, latest_receipt):
    """
    Reconcile shortages CUMULATIVELY across the assignment so partial receipts
    never double-charge the worker for materials still in progress.

    Only unbilled, non-waived shortages for this assignment are refreshed when
    the assignment becomes fully received (or when cumulative rolls/pullers
    tracked on completed receipts fall short of cumulative issued quantities).
    """
    # Clear any unbilled, non-waived prior auto-material shortages (Rolls/Pullers) on this assignment
    # while preserving explicit Damaged / Missing output deductions recorded on receipts.
    billed_receipt_ids = set(
        JobWorkBillLine.objects.filter(
            assignment=assignment,
        )
        .exclude(bill__status=JobWorkBill.STATUS_CANCELLED)
        .values_list("receipt_id", flat=True)
    )
    assignment.shortages.filter(is_waived=False).filter(
        Q(material_name__endswith="(Rolls)") | Q(material_name__endswith="(Pullers)")
    ).exclude(receipt_id__in=billed_receipt_ids).delete()

    # Aggregate total rolls and pullers issued & used across the whole assignment.
    issue_lines = list(
        JobWorkIssueLine.objects.filter(issue__assignment=assignment).select_related("product")
    )
    if not issue_lines:
        return

    receipt_totals = assignment.receipts.aggregate(
        total_rolls_used=Sum("rolls_used"),
        total_pullers_used=Sum("pullers_used"),
    )
    cum_rolls_used = receipt_totals["total_rolls_used"] or ZERO
    cum_pullers_used = receipt_totals["total_pullers_used"] or ZERO

    # Group issued quantities by material & tracking dimension (rolls / pullers).
    roll_materials = {}
    puller_materials = {}
    for line in issue_lines:
        if line.rolls_issued > ZERO:
            entry = roll_materials.setdefault(
                line.product.name, {"issued": ZERO, "rate": line.deduction_rate}
            )
            entry["issued"] += line.rolls_issued
            if line.deduction_rate > entry["rate"]:
                entry["rate"] = line.deduction_rate
        if line.pullers_issued > ZERO:
            entry = puller_materials.setdefault(
                line.product.name, {"issued": ZERO, "rate": line.deduction_rate}
            )
            entry["issued"] += line.pullers_issued
            if line.deduction_rate > entry["rate"]:
                entry["rate"] = line.deduction_rate

    s_date = latest_receipt.receipt_date or timezone.localdate()
    rem_rolls_used = cum_rolls_used
    for name, info in roll_materials.items():
        used_for_item = min(info["issued"], rem_rolls_used)
        rem_rolls_used = max(ZERO, rem_rolls_used - used_for_item)
        short = max(ZERO, info["issued"] - used_for_item)
        if short > ZERO:
            JobWorkShortage.objects.create(
                assignment=assignment,
                receipt=latest_receipt,
                shortage_date=s_date,
                material_name=f"{name} (Rolls)",
                issued_qty=info["issued"],
                used_qty=used_for_item,
                shortage_qty=short,
                deduction_rate=info["rate"],
                deduction_amount=short * info["rate"],
            )

    rem_pullers_used = cum_pullers_used
    for name, info in puller_materials.items():
        used_for_item = min(info["issued"], rem_pullers_used)
        rem_pullers_used = max(ZERO, rem_pullers_used - used_for_item)
        short = max(ZERO, info["issued"] - used_for_item)
        if short > ZERO:
            JobWorkShortage.objects.create(
                assignment=assignment,
                receipt=latest_receipt,
                shortage_date=s_date,
                material_name=f"{name} (Pullers)",
                issued_qty=info["issued"],
                used_qty=used_for_item,
                shortage_qty=short,
                deduction_rate=info["rate"],
                deduction_amount=short * info["rate"],
            )


@transaction.atomic
def receive(
    company,
    assignment,
    warehouse,
    output_product,
    uom,
    good_qty,
    waste_qty,
    rejected_qty,
    rolls_used,
    pullers_used,
    user,
    receipt_date,
    remarks="",
    *,
    damaged_qty=0,
    missing_qty=0,
    damage_deduction_rate=0,
    missing_deduction_rate=0,
    damage_notes="",
    damage_report="",
    damage_photo=None,
):
    from rest_framework.exceptions import PermissionDenied
    from ..permissions import can_receive_jobwork_output

    assignment = (
        JobWorkAssignment.objects.select_for_update()
        .select_related("stage__job_order", "stage__category", "worker")
        .get(pk=assignment.pk)
    )
    if not can_receive_jobwork_output(user, company, assignment.stage.job_order):
        raise PermissionDenied(
            "Only an In-House Manager, allocated Warehouse Manager, or Admin can receive out-product."
        )

    good_qty = _decimal(good_qty, "good_qty")
    waste_qty = _decimal(waste_qty, "waste_qty")
    rejected_qty = _decimal(rejected_qty, "rejected_qty")
    damaged_qty = _decimal(damaged_qty, "damaged_qty")
    missing_qty = _decimal(missing_qty, "missing_qty")
    damage_deduction_rate = _decimal(damage_deduction_rate, "damage_deduction_rate")
    missing_deduction_rate = _decimal(missing_deduction_rate, "missing_deduction_rate")
    rolls_used = _decimal(rolls_used, "rolls_used")
    pullers_used = _decimal(pullers_used, "pullers_used")

    if good_qty + waste_qty + rejected_qty + damaged_qty + missing_qty <= ZERO:
        raise ValidationError(
            {"good_qty": "Enter at least one positive quantity (good, damaged, missing, waste, or rejected)."}
        )
    if assignment.stage.job_order.company_id != company.id or assignment.status == "cancelled":
        raise ValidationError("Invalid or cancelled assignment.")
    if assignment.status == JobWorkAssignment.STATUS_RECEIVED:
        raise ValidationError("This assignment is already fully received.")

    prev = assignment.receipts.aggregate(
        good=Sum("good_qty"),
        damaged=Sum("damaged_qty"),
        missing=Sum("missing_qty"),
    )
    already_good = prev["good"] or ZERO
    already_accounted = already_good + (prev["damaged"] or ZERO) + (prev["missing"] or ZERO)
    this_accounted = good_qty + damaged_qty + missing_qty

    if already_accounted + this_accounted > assignment.assigned_qty:
        remaining = max(ZERO, assignment.assigned_qty - already_accounted)
        raise ValidationError(
            {
                "good_qty": (
                    f"Good + Damaged + Missing ({this_accounted}) cannot exceed remaining assigned quantity ({remaining})."
                )
            }
        )

    split_number = assignment.receipts.count() + 1
    receipt = JobWorkStageReceipt.objects.create(
        company=company,
        assignment=assignment,
        warehouse=warehouse,
        output_product=output_product,
        uom=uom,
        split_number=split_number,
        good_qty=good_qty,
        waste_qty=waste_qty,
        rejected_qty=rejected_qty,
        damaged_qty=damaged_qty,
        missing_qty=missing_qty,
        damage_deduction_rate=damage_deduction_rate,
        missing_deduction_rate=missing_deduction_rate,
        damage_notes=(damage_notes or "")[:255],
        damage_report=(damage_report or "").strip(),
        damage_photo=damage_photo,
        rolls_used=rolls_used,
        pullers_used=pullers_used,
        receipt_date=receipt_date,
        remarks=remarks or "",
        received_by=user,
    )

    if good_qty > ZERO:
        stock, _ = Stock.objects.select_for_update().get_or_create(
            company=company,
            warehouse=warehouse,
            product=output_product,
            uom=uom,
            defaults={"quantity": ZERO},
        )
        Stock.objects.filter(pk=stock.pk).update(quantity=F("quantity") + good_qty)
        StockLedgerEntry.objects.create(
            company=company,
            product=output_product,
            warehouse=warehouse,
            uom=uom,
            quantity_in=good_qty,
            transaction_type="GRN",
            reference=f"Job work receipt {receipt.receipt_number}",
            transaction_date=receipt_date,
            created_by=user,
        )

    # Record Damaged & Missing deductions directly into JobWorkShortage so Bill Passing
    # automatically computes Net Payable = (Good Qty × Rate) − (Material Shortages + Damaged/Missing Deductions).
    s_date = receipt.receipt_date or timezone.localdate()
    if damaged_qty > ZERO and damage_deduction_rate > ZERO:
        JobWorkShortage.objects.create(
            assignment=assignment,
            receipt=receipt,
            shortage_date=s_date,
            material_name=f"{output_product.name} (Damaged Output)",
            issued_qty=assignment.assigned_qty,
            used_qty=good_qty,
            shortage_qty=damaged_qty,
            deduction_rate=damage_deduction_rate,
            deduction_amount=damaged_qty * damage_deduction_rate,
        )
    if missing_qty > ZERO and missing_deduction_rate > ZERO:
        JobWorkShortage.objects.create(
            assignment=assignment,
            receipt=receipt,
            shortage_date=s_date,
            material_name=f"{output_product.name} (Missing / Short Return)",
            issued_qty=assignment.assigned_qty,
            used_qty=good_qty,
            shortage_qty=missing_qty,
            deduction_rate=missing_deduction_rate,
            deduction_amount=missing_qty * missing_deduction_rate,
        )

    total_accounted = already_accounted + this_accounted
    assignment.status = (
        JobWorkAssignment.STATUS_RECEIVED
        if total_accounted >= assignment.assigned_qty
        else JobWorkAssignment.STATUS_PARTIAL
    )
    assignment.save(update_fields=["status", "updated_at"])

    # Reconcile material shortages cumulatively when the assignment completes
    # so partial receipts never trigger duplicate deductions.
    if assignment.status == JobWorkAssignment.STATUS_RECEIVED:
        _reconcile_assignment_shortages(assignment, receipt)

    # Auto-sync Warehouse status on the parent Job Work Order
    order = assignment.stage.job_order
    active_assignments = JobWorkAssignment.objects.filter(
        stage__job_order=order
    ).exclude(status=JobWorkAssignment.STATUS_CANCELLED)
    all_received = active_assignments.exists() and not active_assignments.exclude(
        status=JobWorkAssignment.STATUS_RECEIVED
    ).exists()
    order.warehouse_status = (
        JobWorkOrder.WH_STATUS_RECEIVED if all_received else JobWorkOrder.WH_STATUS_PARTIAL_RECEIVED
    )
    order.warehouse_updated_by = user
    order.warehouse_updated_at = timezone.now()
    order.save(update_fields=["warehouse_status", "warehouse_updated_by", "warehouse_updated_at", "updated_at"])

    # Unlock the next stage in parallel as soon as any split batch good_qty is received
    if good_qty > ZERO:
        refresh_states(order)

    log(
        assignment.stage.job_order,
        "material_received",
        f"{receipt.receipt_number}: {good_qty} good"
        + (f", {damaged_qty} damaged" if damaged_qty > ZERO else "")
        + (f", {missing_qty} missing" if missing_qty > ZERO else "")
        + (f", {waste_qty} waste" if waste_qty > ZERO else "")
        + (f", {rejected_qty} rejected" if rejected_qty > ZERO else "")
        + f" received from {assignment.worker.name}.",
        user,
        assignment.stage,
    )
    return receipt


@transaction.atomic
def waive_shortage(company, shortage_id, user, reason=""):
    shortage = (
        JobWorkShortage.objects.select_for_update()
        .select_related("assignment__stage__job_order", "assignment__stage__category", "receipt")
        .filter(assignment__stage__job_order__company=company, pk=shortage_id)
        .first()
    )
    if not shortage:
        raise ValidationError("Shortage record not found.")
    if shortage.is_waived:
        raise ValidationError("This shortage is already waived.")
    if shortage.receipt_id and JobWorkBillLine.objects.filter(
        receipt_id=shortage.receipt_id,
        bill__status__in=[JobWorkBill.STATUS_APPROVED, JobWorkBill.STATUS_PAID],
    ).exists():
        raise ValidationError("Cannot waive a shortage whose receipt is already on an approved or paid bill.")

    shortage.is_waived = True
    shortage.waive_reason = (reason or "Allowable process loss")[:255]
    shortage.waived_by = user
    shortage.waived_at = timezone.now()
    shortage.save(update_fields=["is_waived", "waive_reason", "waived_by", "waived_at"])

    # If the receipt is on a draft bill, recalculate the draft bill automatically.
    if shortage.receipt_id:
        draft_lines = JobWorkBillLine.objects.select_related("bill").filter(
            receipt_id=shortage.receipt_id,
            bill__status=JobWorkBill.STATUS_DRAFT,
        )
        for bl in draft_lines:
            new_d = (
                shortage.receipt.shortages.filter(is_waived=False).aggregate(total=Sum("deduction_amount"))[
                    "total"
                ]
                or ZERO
            )
            bl.deduction = new_d
            bl.save(update_fields=["deduction"])
            _recompute_bill_totals(bl.bill)

    log(
        shortage.assignment.stage.job_order,
        "shortage_waived",
        f"Shortage waived for {shortage.material_name} (₹{shortage.deduction_amount}): {shortage.waive_reason}",
        user,
        shortage.assignment.stage,
    )
    return shortage


@transaction.atomic
def generate_job_sheet(stage, cut_length_inches, user, zip_end_type="none", sheet_date=None):
    cut_length_inches = _decimal(cut_length_inches, "cut_length_inches", positive=True)
    if zip_end_type not in dict(JobWorkJobSheet.ZIP_END_CHOICES):
        raise ValidationError({"zip_end_type": "Choose none, open_end, or close_end."})

    order = stage.job_order
    bom = (
        BOM.objects.filter(company=order.company, item=order.product, is_active=True, is_deleted=False)
        .prefetch_related("bom_items__raw_material")
        .first()
    )
    if not bom:
        raise ValidationError("No active BOM exists for the finished item.")
    spec = ItemRollSpec.objects.filter(company=order.company, product=order.product, is_active=True).first()
    if not spec:
        raise ValidationError("Set the item's inches-per-roll in Job Work Masters first.")

    margin = ZERO
    if zip_end_type == JobWorkJobSheet.ZIP_END_OPEN:
        margin = spec.open_end_margin_inches
    elif zip_end_type == JobWorkJobSheet.ZIP_END_CLOSE:
        margin = spec.close_end_margin_inches

    qty = stage.planned_qty or order.qty_for_job_work
    effective_cut_length = cut_length_inches + margin
    total_inches = qty * effective_cut_length
    rolls = total_inches / spec.inches_per_roll
    rolls_with_extra = rolls * (Decimal("1") + spec.extra_percent / HUNDRED)

    sheet, _ = JobWorkJobSheet.objects.update_or_create(
        stage=stage,
        defaults={
            "bom": bom,
            "sheet_date": sheet_date or timezone.localdate(),
            "zip_end_type": zip_end_type,
            "margin_inches": margin,
            "cut_length_inches": cut_length_inches,
            "total_inches": total_inches,
            "inches_per_roll": spec.inches_per_roll,
            "rolls_required": rolls,
            "extra_percent": spec.extra_percent,
            "rolls_with_extra": rolls_with_extra,
            "generated_by": user,
        },
    )
    sheet.lines.all().delete()
    JobWorkJobSheetLine.objects.bulk_create(
        [
            JobWorkJobSheetLine(
                job_sheet=sheet,
                product=l.raw_material,
                uom=l.uom,
                qty_per_unit=l.weight_grams,
                required_qty=l.weight_grams * qty,
            )
            for l in bom.bom_items.all()
        ]
    )
    log(
        order,
        "job_sheet_generated",
        f"Cutting job sheet generated from {bom.bom_code} ({cut_length_inches}\" + {margin}\" margin = {rolls_with_extra:.2f} rolls).",
        user,
        stage,
    )
    return sheet


def _recompute_bill_totals(bill):
    agg = bill.lines.aggregate(gross=Sum("amount"), deduction=Sum("deduction"))
    gross = agg["gross"] or ZERO
    deduction = agg["deduction"] or ZERO
    net_taxable = max(ZERO, gross - deduction)
    gst_amt = (net_taxable * (bill.gst_percent or ZERO)) / HUNDRED
    tds_amt = (net_taxable * (bill.tds_percent or ZERO)) / HUNDRED
    payable = max(ZERO, net_taxable + gst_amt - tds_amt)

    bill.gross_amount = gross
    bill.deduction_amount = deduction
    bill.gst_amount = gst_amt
    bill.tds_amount = tds_amt
    bill.payable_amount = payable
    bill.save(
        update_fields=[
            "gross_amount",
            "deduction_amount",
            "gst_amount",
            "tds_amount",
            "payable_amount",
            "updated_at",
        ]
    )
    return bill


@transaction.atomic
def make_bill(
    company,
    worker,
    receipt_ids,
    user,
    bill_date,
    remarks="",
    *,
    gst_percent=0,
    tds_percent=0,
):
    if not receipt_ids:
        raise ValidationError({"receipt_ids": "Select at least one unbilled receipt."})
    gst_pct = _decimal(gst_percent, "gst_percent")
    tds_pct = _decimal(tds_percent, "tds_percent")
    if gst_pct > HUNDRED or tds_pct > HUNDRED:
        raise ValidationError("GST and TDS percentages must be between 0 and 100.")

    unique_ids = list(dict.fromkeys(int(x) for x in receipt_ids))
    receipts = list(
        JobWorkStageReceipt.objects.select_for_update()
        .select_related("assignment__worker", "assignment__stage__job_order")
        .filter(company=company, assignment__worker=worker, pk__in=unique_ids)
        .exclude(
            bill_lines__bill__status__in=[
                JobWorkBill.STATUS_DRAFT,
                JobWorkBill.STATUS_APPROVED,
                JobWorkBill.STATUS_PARTIALLY_PAID,
                JobWorkBill.STATUS_PAID,
            ]
        )
    )
    if len(receipts) != len(unique_ids):
        raise ValidationError("One or more selected receipts are already billed or do not belong to this worker.")

    bill = JobWorkBill.objects.create(
        company=company,
        worker=worker,
        bill_date=bill_date,
        gst_percent=gst_pct,
        tds_percent=tds_pct,
        remarks=remarks or "",
        created_by=user,
    )
    auto_assign_financial_year(bill, company)
    if bill.financial_year_id:
        bill.save(update_fields=["financial_year"])

    for r in receipts:
        amount = r.good_qty * r.assignment.rate
        d = r.shortages.filter(is_waived=False).aggregate(total=Sum("deduction_amount"))["total"] or ZERO
        JobWorkBillLine.objects.create(
            bill=bill,
            assignment=r.assignment,
            receipt=r,
            qty=r.good_qty,
            rate=r.assignment.rate,
            amount=amount,
            deduction=d,
        )

    _recompute_bill_totals(bill)
    return bill


def _sync_bill_payment_state(bill, user=None):
    """Recalculates bill.paid_amount and transitions bill status (approved / partially_paid / paid)."""
    posted = bill.payments.filter(status=JobWorkPayment.STATUS_POSTED).order_by("-payment_date", "-id")
    agg = posted.aggregate(amt=Sum("amount"), tds=Sum("tds_amount"))
    total_paid = (agg["amt"] or ZERO) + (agg["tds"] or ZERO)
    latest = posted.first()

    bill.paid_amount = total_paid
    if bill.status != JobWorkBill.STATUS_CANCELLED:
        if total_paid >= bill.payable_amount and (bill.payable_amount > ZERO or total_paid > ZERO):
            bill.status = JobWorkBill.STATUS_PAID
            bill.paid_by = user or bill.paid_by
            bill.paid_at = timezone.now()
        elif total_paid > ZERO:
            bill.status = JobWorkBill.STATUS_PARTIALLY_PAID
            bill.paid_by = user or bill.paid_by
            bill.paid_at = timezone.now()
        else:
            bill.status = JobWorkBill.STATUS_APPROVED
            bill.paid_by = None
            bill.paid_at = None

    if latest:
        bill.payment_mode = latest.payment_mode[:40]
        bill.payment_reference = latest.payment_reference[:120]
    elif total_paid == ZERO:
        bill.payment_mode = ""
        bill.payment_reference = ""

    if user:
        bill.updated_by = user
    bill.save(
        update_fields=[
            "paid_amount",
            "status",
            "paid_by",
            "paid_at",
            "payment_mode",
            "payment_reference",
            "updated_by",
            "updated_at",
        ]
    )
    return bill


def _sync_payment_term_state(term):
    if not term:
        return None
    agg = term.payments.filter(status=JobWorkPayment.STATUS_POSTED).aggregate(
        amt=Sum("amount"), tds=Sum("tds_amount")
    )
    total_paid = (agg["amt"] or ZERO) + (agg["tds"] or ZERO)
    term.paid_amount = total_paid
    if term.planned_amount > ZERO and total_paid >= term.planned_amount:
        term.status = JobWorkPaymentTerm.STATUS_PAID
    elif total_paid > ZERO:
        term.status = JobWorkPaymentTerm.STATUS_PARTIAL
    else:
        term.status = JobWorkPaymentTerm.STATUS_PENDING
    term.save(update_fields=["paid_amount", "status", "updated_at"])
    return term


@transaction.atomic
def approve_bill(company, bill_id, user):
    bill = JobWorkBill.objects.select_for_update().filter(company=company, pk=bill_id).first()
    if not bill:
        raise ValidationError("Bill not found.")
    if bill.status != JobWorkBill.STATUS_DRAFT:
        raise ValidationError("Only draft bills can be approved.")
    bill.status = JobWorkBill.STATUS_APPROVED
    bill.approved_by = user
    bill.approved_at = timezone.now()
    bill.updated_by = user
    bill.save(update_fields=["status", "approved_by", "approved_at", "updated_by", "updated_at"])
    return bill


@transaction.atomic
def pay_bill(
    company,
    bill_id,
    user,
    payment_mode="",
    payment_reference="",
    *,
    amount=None,
    tds_amount=0,
    payment_date=None,
    term_label="",
    payment_type=None,
    payment_term_id=None,
    remarks="",
):
    """
    Records a full OR partial (multi-term) payment against an Approved / Partially Paid Job Work Bill.
    If `amount` is omitted, settles the full remaining balance (backward-compatible with one-click Mark Paid).
    """
    bill = (
        JobWorkBill.objects.select_for_update()
        .select_related("worker")
        .filter(company=company, pk=bill_id)
        .first()
    )
    if not bill:
        raise ValidationError("Bill not found.")
    if bill.status not in (JobWorkBill.STATUS_APPROVED, JobWorkBill.STATUS_PARTIALLY_PAID):
        raise ValidationError("Only approved or partially paid bills can accept payments.")

    remaining = bill.balance_amount
    tds = _decimal(tds_amount, "tds_amount")
    if amount in (None, ""):
        pay_amt = max(ZERO, remaining - tds)
    else:
        pay_amt = _decimal(amount, "amount")

    settled = pay_amt + tds
    if settled <= ZERO and remaining > ZERO:
        raise ValidationError({"amount": "Payment amount must be greater than zero."})
    if remaining > ZERO and settled > remaining + Decimal("0.01"):
        raise ValidationError(
            {"amount": f"Payment ({settled:.2f}) exceeds remaining bill balance ({remaining:.2f})."}
        )

    # Link to the bill's job work order automatically when all lines share one order
    order_ids = list(
        bill.lines.values_list("assignment__stage__job_order_id", flat=True).distinct()
    )
    linked_order = (
        JobWorkOrder.objects.filter(company=company, pk=order_ids[0]).first()
        if len(order_ids) == 1
        else None
    )

    term = None
    if payment_term_id:
        term = JobWorkPaymentTerm.objects.filter(company=company, pk=payment_term_id).first()
        if not term:
            raise ValidationError({"payment_term": "Payment term not found."})
        if not linked_order:
            linked_order = term.job_order

    existing_count = bill.payments.filter(status=JobWorkPayment.STATUS_POSTED).count()
    is_final = remaining <= settled + Decimal("0.01")
    inferred_type = (
        payment_type
        if payment_type in dict(JobWorkPayment.TYPE_CHOICES)
        else (JobWorkPayment.TYPE_FINAL if is_final else JobWorkPayment.TYPE_INSTALLMENT)
    )
    label = (term_label or (term.term_label if term else "") or (
        "Final Settlement" if is_final and existing_count > 0 else f"Term {existing_count + 1} Payment"
    ))[:120]

    payment = JobWorkPayment.objects.create(
        company=company,
        job_order=linked_order,
        bill=bill,
        payment_term=term,
        worker=bill.worker,
        payment_type=inferred_type,
        term_label=label,
        payment_date=payment_date or timezone.localdate(),
        amount=pay_amt,
        tds_amount=tds,
        payment_mode=(payment_mode or "NEFT")[:40],
        payment_reference=(payment_reference or "")[:120],
        recorded_by=user,
        remarks=(remarks or "")[:255],
        created_by=user,
    )
    auto_assign_financial_year(payment, company)
    if payment.financial_year_id:
        payment.save(update_fields=["financial_year"])

    _sync_bill_payment_state(bill, user=user)
    if term:
        _sync_payment_term_state(term)

    if linked_order:
        ref_txt = f" · Ref {payment.payment_reference}" if payment.payment_reference else ""
        log(
            linked_order,
            "payment_recorded",
            f"{payment.payment_number} ({label}) recorded against {bill.bill_number}: "
            f"₹{pay_amt:.2f}" + (f" + TDS ₹{tds:.2f}" if tds > ZERO else "") +
            f" via {payment.payment_mode}{ref_txt}. Bill balance: ₹{bill.balance_amount:.2f}.",
            user,
        )

    return bill


@transaction.atomic
def record_payment(
    company,
    user,
    *,
    job_order_id=None,
    bill_id=None,
    worker_id=None,
    payment_term_id=None,
    payment_type=JobWorkPayment.TYPE_ADVANCE,
    term_label="",
    payment_date=None,
    amount=0,
    tds_amount=0,
    payment_mode="NEFT",
    payment_reference="",
    remarks="",
):
    """
    Records a standalone multi-term payment (e.g., Term 1 Advance directly on a Job Work Order
    before billing, OR a part payment linked to a specific Job Work Bill).
    """
    if bill_id:
        bill = pay_bill(
            company,
            bill_id,
            user,
            payment_mode=payment_mode,
            payment_reference=payment_reference,
            amount=amount,
            tds_amount=tds_amount,
            payment_date=payment_date,
            term_label=term_label,
            payment_type=payment_type,
            payment_term_id=payment_term_id,
            remarks=remarks,
        )
        return bill.payments.filter(status=JobWorkPayment.STATUS_POSTED).order_by("-id").first()

    order = None
    if job_order_id:
        order = JobWorkOrder.objects.filter(company=company, pk=job_order_id).first()
        if not order:
            raise ValidationError({"job_order": "Job work order not found."})
        if order.job_work_mode == JobWorkOrder.MODE_INTERNAL:
            raise ValidationError("Payments are only applicable to External Job Work orders.")

    term = None
    if payment_term_id:
        term = JobWorkPaymentTerm.objects.select_related("job_order", "worker").filter(
            company=company, pk=payment_term_id
        ).first()
        if not term:
            raise ValidationError({"payment_term": "Payment term not found."})
        if not order:
            order = term.job_order

    worker = None
    if worker_id:
        worker = JobWorker.objects.filter(company=company, pk=worker_id).first()
        if not worker:
            raise ValidationError({"worker": "Job worker not found."})
    elif term and term.worker_id:
        worker = term.worker

    if not order and not worker:
        raise ValidationError("Select a Job Work Order, Worker Bill, or Job Worker for this payment.")

    pay_amt = _decimal(amount, "amount", positive=True)
    tds = _decimal(tds_amount, "tds_amount")
    if payment_type not in dict(JobWorkPayment.TYPE_CHOICES):
        payment_type = JobWorkPayment.TYPE_ADVANCE

    existing_count = (
        JobWorkPayment.objects.filter(
            company=company, job_order=order, status=JobWorkPayment.STATUS_POSTED
        ).count()
        if order
        else 0
    )
    label = (
        term_label
        or (term.term_label if term else "")
        or (
            f"Term {existing_count + 1} Advance"
            if payment_type == JobWorkPayment.TYPE_ADVANCE
            else f"Term {existing_count + 1} Payment"
        )
    )[:120]

    payment = JobWorkPayment.objects.create(
        company=company,
        job_order=order,
        bill=None,
        payment_term=term,
        worker=worker,
        payment_type=payment_type,
        term_label=label,
        payment_date=payment_date or timezone.localdate(),
        amount=pay_amt,
        tds_amount=tds,
        payment_mode=(payment_mode or "NEFT")[:40],
        payment_reference=(payment_reference or "")[:120],
        recorded_by=user,
        remarks=(remarks or "")[:255],
        created_by=user,
    )
    auto_assign_financial_year(payment, company)
    if payment.financial_year_id:
        payment.save(update_fields=["financial_year"])

    if term:
        _sync_payment_term_state(term)

    if order:
        worker_txt = f" to {worker.name}" if worker else ""
        ref_txt = f" · Ref {payment.payment_reference}" if payment.payment_reference else ""
        log(
            order,
            "payment_recorded",
            f"{payment.payment_number} ({label}){worker_txt}: ₹{pay_amt:.2f}"
            + (f" + TDS ₹{tds:.2f}" if tds > ZERO else "")
            + f" via {payment.payment_mode}{ref_txt}.",
            user,
        )

    return payment


@transaction.atomic
def cancel_payment(company, payment_id, user, reason=""):
    payment = (
        JobWorkPayment.objects.select_for_update()
        .select_related("bill", "payment_term", "job_order")
        .filter(company=company, pk=payment_id)
        .first()
    )
    if not payment:
        raise ValidationError("Payment record not found.")
    if payment.status == JobWorkPayment.STATUS_CANCELLED:
        raise ValidationError("Payment is already cancelled.")

    payment.status = JobWorkPayment.STATUS_CANCELLED
    payment.cancel_reason = (reason or "")[:255]
    payment.updated_by = user
    payment.save(update_fields=["status", "cancel_reason", "updated_by", "updated_at"])

    if payment.bill_id:
        _sync_bill_payment_state(payment.bill, user=user)
    if payment.payment_term_id:
        _sync_payment_term_state(payment.payment_term)
    if payment.job_order_id:
        log(
            payment.job_order,
            "payment_cancelled",
            f"Cancelled payment {payment.payment_number} ({payment.term_label or payment.get_payment_type_display()} · "
            f"₹{payment.amount:.2f}). {payment.cancel_reason}".strip(),
            user,
        )
    return payment


@transaction.atomic
def save_order_payment_terms(order_id, user, terms):
    """
    Replaces/updates the planned multi-term payment schedule on a Job Work Order.
    Existing terms with recorded payments are updated in place (never orphaned).
    """
    order = JobWorkOrder.objects.select_for_update().get(pk=order_id)
    if order.status == JobWorkOrder.STATUS_CANCELLED:
        raise ValidationError("Cannot edit payment terms on a cancelled job work order.")

    company = order.company
    existing_by_id = {t.id: t for t in order.payment_terms.filter(is_deleted=False)}
    kept_ids = set()

    for idx, row in enumerate(terms or [], start=1):
        term_id = row.get("id")
        label = (row.get("term_label") or f"Term {idx}").strip()[:120]
        pct = _decimal(row.get("percentage", 0), "percentage")
        planned = _decimal(row.get("planned_amount", 0), "planned_amount")
        due_date = row.get("due_date") or None
        notes = (row.get("notes") or "")[:255]
        worker = None
        if row.get("worker"):
            worker = JobWorker.objects.filter(company=company, pk=row["worker"]).first()

        if term_id and int(term_id) in existing_by_id:
            term = existing_by_id[int(term_id)]
            term.sequence = idx
            term.term_label = label
            term.percentage = pct
            term.planned_amount = planned
            term.due_date = due_date
            term.worker = worker
            term.notes = notes
            term.updated_by = user
            term.save()
            _sync_payment_term_state(term)
            kept_ids.add(term.id)
        else:
            term = JobWorkPaymentTerm.objects.create(
                company=company,
                job_order=order,
                worker=worker,
                sequence=idx,
                term_label=label,
                percentage=pct,
                planned_amount=planned,
                due_date=due_date,
                notes=notes,
                created_by=user,
            )
            kept_ids.add(term.id)

    # Remove deleted terms that have no posted payments
    for tid, old_term in existing_by_id.items():
        if tid not in kept_ids:
            if old_term.payments.filter(status=JobWorkPayment.STATUS_POSTED).exists():
                raise ValidationError(
                    f"Cannot remove '{old_term.term_label}' because payments are already recorded against it."
                )
            old_term.delete()

    log(
        order,
        "payment_terms_updated",
        f"Updated payment schedule with {len(kept_ids)} term(s).",
        user,
    )
    return list(order.payment_terms.filter(is_deleted=False).order_by("sequence", "id"))


def _get_or_create_supplier_for_worker(company, worker, order, user):
    """
    Finds or auto-creates a Supplier record corresponding to a JobWorker (or External Warehouse)
    so Purchase Orders raised from Job Work integrate seamlessly with the standard Purchases PO flow.
    """
    from apps.suppliers.models import Supplier

    target_name = (
        worker.name.strip()
        if worker
        else (order.warehouse.name.strip() if order.warehouse_id else "External Job Work Vendor")
    )
    existing = (
        Supplier.objects.filter(company=company, is_deleted=False, name__iexact=target_name)
        .order_by("id")
        .first()
    )
    if existing:
        return existing

    base_code = (
        f"JW-{company.id}-{worker.worker_code}"
        if worker and worker.worker_code
        else f"JW-{company.id}-WH-{order.warehouse_id or order.id}"
    )[:26]
    code = base_code
    seq = 1
    while Supplier.all_objects.filter(supplier_code=code).exists():
        seq += 1
        code = f"{base_code[:22]}-{seq}"

    return Supplier.objects.create(
        company=company,
        supplier_code=code,
        name=target_name,
        phone=(
            worker.phone
            if worker and worker.phone
            else (order.warehouse.phone if order.warehouse_id and order.warehouse.phone else "0000000000")
        )[:20],
        tax_number=(worker.gst_number if worker else "")[:50],
        is_tax_registered=bool(worker and worker.gst_number),
        notes=f"Auto-linked from Job Work ({worker.worker_code if worker else order.order_number})",
        created_by=user,
    )


def _serialize_po_summary(po):
    items = list(po.items.select_related("product", "uom").all())
    total_amt = sum(((it.quantity or ZERO) * (it.rate or ZERO) for it in items), ZERO)
    total_tax = sum((it.tax_amount or ZERO for it in items), ZERO)
    total_qty = sum((it.quantity or ZERO for it in items), ZERO)
    return {
        "id": po.id,
        "order_number": po.order_number,
        "status": po.status,
        "status_display": po.get_status_display(),
        "order_date": po.order_date.isoformat() if po.order_date else None,
        "expected_delivery": po.expected_delivery.isoformat() if po.expected_delivery else None,
        "supplier": po.supplier_id,
        "supplier_name": po.supplier.name if po.supplier_id else "",
        "total_qty": float(total_qty),
        "total_amount": float(total_amt),
        "grand_total": float(total_amt + total_tax),
        "remarks": po.remarks or "",
        "approval_remarks": po.approval_remarks or "",
        "created_by_name": (
            po.created_by.get_full_name() or po.created_by.username if po.created_by_id else None
        ),
        "approved_by_name": (
            po.approved_by.get_full_name() or po.approved_by.username if po.approved_by_id else None
        ),
        "approved_at": po.approved_at.isoformat() if po.approved_at else None,
    }


@transaction.atomic
def raise_jobwork_po(
    company,
    order_id,
    user,
    *,
    worker_id=None,
    supplier_id=None,
    quantity=None,
    rate=None,
    expected_delivery=None,
    remarks="",
    auto_approve=False,
):
    """
    Raises a standard Purchase Order (as-usual PO flow) linked to a Job Work Order.
    - Manager calls with auto_approve=False -> creates a Draft PO for Admin approval.
    - Admin Direct Pay calls with auto_approve=True -> auto-generates an Approved PO.
    """
    from decimal import ROUND_HALF_UP
    from apps.accounting.services import get_financial_year_for_date
    from apps.purchases.models import PurchaseOrder, PurchaseOrderItem
    from apps.purchases.utils.po_number import generate_po_number
    from apps.suppliers.models import Supplier

    order = (
        JobWorkOrder.objects.select_for_update()
        .select_related("product", "uom", "warehouse")
        .filter(company=company, pk=order_id)
        .first()
    )
    if not order:
        raise ValidationError("Job work order not found.")
    if order.job_work_mode == JobWorkOrder.MODE_INTERNAL:
        raise ValidationError("PO and payment actions are only applicable to External Job Work orders.")
    if order.status == JobWorkOrder.STATUS_CANCELLED:
        raise ValidationError("Cannot raise a PO for a cancelled job work order.")

    active_assignments = list(
        JobWorkAssignment.objects.filter(stage__job_order=order)
        .exclude(status=JobWorkAssignment.STATUS_CANCELLED)
        .select_related("worker", "job_type", "stage__category")
        .prefetch_related("receipts")
        .order_by("stage__sequence", "id")
    )

    worker = None
    if worker_id:
        worker = JobWorker.objects.filter(company=company, pk=worker_id).first()
        if not worker:
            raise ValidationError({"worker": "Job worker not found."})
    elif active_assignments:
        worker = active_assignments[0].worker

    if supplier_id:
        supplier = Supplier.objects.filter(company=company, pk=supplier_id, is_deleted=False).first()
        if not supplier:
            raise ValidationError({"supplier": "Supplier not found."})
    else:
        supplier = _get_or_create_supplier_for_worker(company, worker, order, user)

    # Infer quantity & rate from active receipts / assignments if not explicitly passed
    total_good = sum(
        (sum((r.good_qty or ZERO for r in a.receipts.all()), ZERO) for a in active_assignments),
        ZERO,
    )
    total_assigned = sum((a.assigned_qty or ZERO for a in active_assignments), ZERO)

    if quantity not in (None, ""):
        po_qty = _decimal(quantity, "quantity", positive=True)
    elif total_good > ZERO:
        po_qty = total_good
    elif total_assigned > ZERO:
        po_qty = total_assigned
    else:
        po_qty = order.qty_for_job_work

    if rate not in (None, ""):
        po_rate = _decimal(rate, "rate")
    else:
        matching_assign = next(
            (a for a in active_assignments if (not worker or a.worker_id == worker.id) and (a.rate or ZERO) > ZERO),
            None,
        ) or next((a for a in active_assignments if (a.rate or ZERO) > ZERO), None)
        if matching_assign:
            po_rate = matching_assign.rate
        else:
            acct_est = get_order_accounts(order)
            po_rate = Decimal(str(acct_est["summary"].get("suggested_unit_rate") or 0))

    today = timezone.localdate()
    fy = get_financial_year_for_date(company, today)
    po_number = generate_po_number(company, fy)

    default_remarks = (
        f"Job Work PO for {order.order_number}"
        + (f" · Worker: {worker.name} ({worker.worker_code})" if worker else "")
        + (f" · Warehouse: {order.warehouse.name}" if order.warehouse_id else "")
    )
    po_remarks = (remarks or "").strip() or default_remarks

    po = PurchaseOrder.objects.create(
        company=company,
        supplier=supplier,
        order_number=po_number,
        expected_delivery=expected_delivery or order.due_date,
        status="approved" if auto_approve else "draft",
        source="job_work",
        source_job_work_order=order,
        source_sales_order=order.sales_order if order.sales_order_id else None,
        remarks=po_remarks,
        shipping_name=(order.warehouse.name if order.warehouse_id else "")[:255],
        shipping_address_line1=(order.warehouse.location if order.warehouse_id else "")[:255],
        approved_by=user if auto_approve else None,
        approved_at=timezone.now() if auto_approve else None,
        approval_remarks="Auto-generated & approved via Admin Direct Pay" if auto_approve else "",
        financial_year=fy,
        created_by=user,
    )

    PurchaseOrderItem.objects.create(
        purchase_order=po,
        product=order.product,
        quantity=po_qty.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP),
        uom=order.uom,
        rate=po_rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    )

    log(
        order,
        "po_raised",
        f"{'Auto-generated & approved' if auto_approve else 'Raised draft'} Purchase Order {po.order_number} "
        f"for {supplier.name} ({po_qty:.2f} {order.uom.code} @ ₹{po_rate:.2f} = ₹{(po_qty * po_rate):.2f}).",
        user,
    )
    return po


@transaction.atomic
def admin_direct_pay_order(
    company,
    order_id,
    user,
    *,
    worker_id=None,
    supplier_id=None,
    amount=None,
    tds_amount=0,
    quantity=None,
    rate=None,
    payment_date=None,
    payment_mode="NEFT",
    payment_reference="",
    term_label="",
    remarks="",
):
    """
    Admin one-click Direct Pay for a Job Work Order:
    1. Automatically generates & approves a Purchase Order (or auto-approves an existing draft PO on this order).
    2. Records the payment release immediately on the Job Work Order & Accounts ledger.
    """
    from rest_framework.exceptions import PermissionDenied
    from apps.purchases.models import PurchaseOrder
    from ..permissions import is_company_admin

    if not is_company_admin(user, company):
        raise PermissionDenied("Only Admin can perform Direct Pay with auto-generated PO.")

    order = (
        JobWorkOrder.objects.select_for_update()
        .select_related("product", "uom", "warehouse")
        .filter(company=company, pk=order_id)
        .first()
    )
    if not order:
        raise ValidationError("Job work order not found.")
    if order.job_work_mode == JobWorkOrder.MODE_INTERNAL:
        raise ValidationError("PO and payment actions are only applicable to External Job Work orders.")
    if order.status == JobWorkOrder.STATUS_CANCELLED:
        raise ValidationError("Cannot direct pay a cancelled job work order.")

    accounts_before = get_order_accounts(order)
    summary = accounts_before["summary"]

    active_assignments = list(
        JobWorkAssignment.objects.filter(stage__job_order=order)
        .exclude(status=JobWorkAssignment.STATUS_CANCELLED)
        .select_related("worker")
        .order_by("stage__sequence", "id")
    )
    resolved_worker_id = worker_id or (active_assignments[0].worker_id if active_assignments else None)

    tds = _decimal(tds_amount, "tds_amount")
    if amount not in (None, ""):
        pay_amt = _decimal(amount, "amount", positive=True)
    else:
        qty_val = _decimal(quantity, "quantity", positive=True) if quantity not in (None, "") else order.qty_for_job_work
        rate_val = _decimal(rate, "rate") if rate not in (None, "") else ZERO
        inferred = (
            qty_val * rate_val
            if rate_val > ZERO
            else Decimal(str(summary["balance_payable"] or summary["earned_net_payable"] or summary["estimated_value"] or 0))
        )
        pay_amt = max(ZERO, inferred - tds)
        if pay_amt <= ZERO:
            raise ValidationError({"amount": "Enter a payment amount or rate greater than zero."})

    # Step 1: Ensure an Approved PO exists for this Job Work Order (auto-create or auto-approve draft)
    existing_po = (
        PurchaseOrder.objects.filter(company=company, source_job_work_order=order, is_deleted=False)
        .exclude(status="cancelled")
        .order_by("-id")
        .first()
    )
    po_auto_created = False
    if existing_po:
        po = existing_po
        if po.status == "draft":
            po.status = "approved"
            po.approved_by = user
            po.approved_at = timezone.now()
            po.approval_remarks = "Auto-approved via Admin Direct Pay"
            po.save(update_fields=["status", "approved_by", "approved_at", "approval_remarks", "updated_at"])
            log(
                order,
                "po_approved",
                f"Auto-approved existing Purchase Order {po.order_number} during Admin Direct Pay.",
                user,
            )
    else:
        po_qty = _decimal(quantity, "quantity", positive=True) if quantity not in (None, "") else (
            Decimal(str(sum(row["good_qty"] for row in accounts_before["payable_breakdown"])))
            if sum(row["good_qty"] for row in accounts_before["payable_breakdown"]) > 0
            else order.qty_for_job_work
        )
        if rate not in (None, "") and _decimal(rate, "rate") > ZERO:
            po_rate = _decimal(rate, "rate")
        else:
            po_rate = ((pay_amt + tds) / po_qty) if po_qty > ZERO else ZERO
        po = raise_jobwork_po(
            company,
            order.pk,
            user,
            worker_id=resolved_worker_id,
            supplier_id=supplier_id,
            quantity=po_qty,
            rate=po_rate,
            remarks=remarks or f"Auto-generated via Admin Direct Pay for {order.order_number}",
            auto_approve=True,
        )
        po_auto_created = True

    # Step 2: Record the payment immediately on this Job Work Order
    remaining_before = Decimal(str(summary["balance_payable"] or 0))
    is_full = remaining_before <= ZERO or (pay_amt + tds) >= remaining_before - Decimal("0.01")
    payment = record_payment(
        company,
        user,
        job_order_id=order.pk,
        worker_id=resolved_worker_id,
        payment_type=JobWorkPayment.TYPE_FINAL if is_full else JobWorkPayment.TYPE_INSTALLMENT,
        term_label=(term_label or f"Direct Pay ({po.order_number})")[:120],
        payment_date=payment_date or timezone.localdate(),
        amount=pay_amt,
        tds_amount=tds,
        payment_mode=payment_mode or "NEFT",
        payment_reference=payment_reference or "",
        remarks=(f"{remarks} · Auto PO {po.order_number}" if remarks else f"Admin Direct Pay · Auto PO {po.order_number}")[:255],
    )

    return {
        "purchase_order": _serialize_po_summary(po),
        "po_auto_created": po_auto_created,
        "payment": payment,
    }


def _default_stage_rate(company, category_id, uom_id=None):
    """Returns (default_rate, job_type_name) for an active JobWorkType in the stage category."""
    from ..models import JobWorkType

    qs = JobWorkType.objects.filter(
        company=company, category_id=category_id, is_active=True, is_deleted=False, default_rate__gt=0
    ).order_by("id")
    jt = (qs.filter(uom_id=uom_id).first() if uom_id else None) or qs.first()
    if jt:
        return (jt.default_rate or ZERO), jt.name
    return ZERO, ""


def get_order_accounts(order):
    """Complete live multi-term accounts summary, payable breakdown & linked POs for a single Job Work Order."""
    from apps.purchases.models import PurchaseOrder

    assignments = list(
        JobWorkAssignment.objects.filter(stage__job_order=order)
        .exclude(status=JobWorkAssignment.STATUS_CANCELLED)
        .select_related("stage__category", "stage__uom", "worker", "job_type__uom")
        .prefetch_related("receipts__shortages", "receipts__bill_lines__bill", "shortages")
        .order_by("stage__sequence", "id")
    )

    payable_breakdown = []
    estimated_value = ZERO
    earned_gross = ZERO
    total_shortage_deductions = ZERO
    stages_with_assigned_rate = set()
    rate_basis_label = "Worker Assignment Rate"

    for a in assignments:
        qty_assigned = a.assigned_qty or ZERO
        rate_val = a.rate or ZERO
        if rate_val > ZERO:
            stages_with_assigned_rate.add(a.stage_id)
        est = qty_assigned * rate_val
        estimated_value += est

        recs = list(a.receipts.all())
        good_qty = sum((r.good_qty or ZERO for r in recs), ZERO)
        damaged_qty = sum((r.damaged_qty or ZERO for r in recs), ZERO)
        missing_qty = sum((r.missing_qty or ZERO for r in recs), ZERO)
        gross = good_qty * rate_val
        earned_gross += gross

        ded = sum((s.deduction_amount or ZERO for s in a.shortages.all() if not s.is_waived), ZERO)
        total_shortage_deductions += ded
        net = max(ZERO, gross - ded)

        unbilled_cnt = 0
        for r in recs:
            is_billed = any(bl.bill.status != JobWorkBill.STATUS_CANCELLED for bl in r.bill_lines.all())
            if not is_billed:
                unbilled_cnt += 1

        payable_breakdown.append(
            {
                "assignment_id": a.id,
                "is_estimated_stage": False,
                "stage_name": a.stage.category.name,
                "worker_id": a.worker_id,
                "worker_name": a.worker.name,
                "worker_code": a.worker.worker_code,
                "worker_phone": a.worker.phone or "",
                "worker_city": a.worker.city or "",
                "job_type_name": a.job_type.name if a.job_type_id else "",
                "uom_code": a.job_type.uom.code if a.job_type_id and a.job_type.uom_id else (order.uom.code if order.uom_id else ""),
                "assigned_qty": float(qty_assigned),
                "good_qty": float(good_qty),
                "damaged_qty": float(damaged_qty),
                "missing_qty": float(missing_qty),
                "rate": float(rate_val),
                "estimated_amount": float(est),
                "earned_gross": float(gross),
                "deductions": float(ded),
                "earned_net": float(net),
                "unbilled_receipts_count": unbilled_cnt,
                "status": a.status,
            }
        )

    # For active non-skipped stages without a priced worker assignment yet, estimate from stage default JobWorkType rates
    active_stages = list(
        order.stages.exclude(status=JobWorkStage.STATUS_SKIPPED)
        .select_related("category", "uom")
        .order_by("sequence", "id")
    )
    used_stage_default = False
    for st in active_stages:
        if st.id in stages_with_assigned_rate:
            continue
        stage_qty = st.planned_qty or order.qty_for_job_work or ZERO
        if stage_qty <= ZERO:
            continue
        def_rate, jt_name = _default_stage_rate(order.company, st.category_id, st.uom_id or order.uom_id)
        if def_rate > ZERO:
            est_amt = stage_qty * def_rate
            estimated_value += est_amt
            used_stage_default = True
            wh_label = (
                f"{order.warehouse.code} · {order.warehouse.name}"
                if order.warehouse_id
                else "External / Stage Default"
            )
            payable_breakdown.append(
                {
                    "assignment_id": -st.id,
                    "is_estimated_stage": True,
                    "stage_name": st.category.name,
                    "worker_id": None,
                    "worker_name": wh_label,
                    "worker_code": "EST",
                    "worker_phone": order.warehouse.phone if order.warehouse_id else "",
                    "worker_city": order.warehouse.location if order.warehouse_id else "",
                    "job_type_name": jt_name or "Default stage rate",
                    "uom_code": st.uom.code if st.uom_id else (order.uom.code if order.uom_id else ""),
                    "assigned_qty": float(stage_qty),
                    "good_qty": 0.0,
                    "damaged_qty": 0.0,
                    "missing_qty": 0.0,
                    "rate": float(def_rate),
                    "estimated_amount": float(est_amt),
                    "earned_gross": 0.0,
                    "deductions": 0.0,
                    "earned_net": float(est_amt),
                    "unbilled_receipts_count": 0,
                    "status": "estimated",
                }
            )

    if used_stage_default and not stages_with_assigned_rate:
        rate_basis_label = "Stage Default Job Work Rate"

    # Last-resort internal cost fallback: Product.purchase_price if no assignments & no stage default rates > 0
    if estimated_value <= ZERO and order.product_id and (order.product.purchase_price or ZERO) > ZERO:
        prod_rate = order.product.purchase_price
        order_qty = order.qty_for_job_work or ZERO
        est_amt = order_qty * prod_rate
        estimated_value = est_amt
        rate_basis_label = "Product Base Cost"
        wh_label = (
            f"{order.warehouse.code} · {order.warehouse.name}"
            if order.warehouse_id
            else "Job Work Order Estimate"
        )
        payable_breakdown.append(
            {
                "assignment_id": -order.id,
                "is_estimated_stage": True,
                "stage_name": "All Stages (Order Estimate)",
                "worker_id": None,
                "worker_name": wh_label,
                "worker_code": "EST",
                "worker_phone": order.warehouse.phone if order.warehouse_id else "",
                "worker_city": order.warehouse.location if order.warehouse_id else "",
                "job_type_name": order.product.name,
                "uom_code": order.uom.code if order.uom_id else "",
                "assigned_qty": float(order_qty),
                "good_qty": 0.0,
                "damaged_qty": 0.0,
                "missing_qty": 0.0,
                "rate": float(prod_rate),
                "estimated_amount": float(est_amt),
                "earned_gross": 0.0,
                "deductions": 0.0,
                "earned_net": float(est_amt),
                "unbilled_receipts_count": 0,
                "status": "estimated",
            }
        )

    earned_net_payable = max(ZERO, earned_gross - total_shortage_deductions)

    bills_qs = (
        JobWorkBill.objects.filter(
            company=order.company,
            lines__assignment__stage__job_order=order,
        )
        .exclude(status=JobWorkBill.STATUS_CANCELLED)
        .select_related("worker")
        .distinct()
        .order_by("-bill_date", "-id")
    )
    bills = list(bills_qs)
    bill_ids = [b.id for b in bills]

    billed_gross = sum((b.gross_amount or ZERO for b in bills), ZERO)
    shortage_deductions = max(
        total_shortage_deductions,
        sum((b.deduction_amount or ZERO for b in bills), ZERO),
    )
    gst_total = sum((b.gst_amount or ZERO for b in bills), ZERO)
    tds_total = sum((b.tds_amount or ZERO for b in bills), ZERO)
    total_billed_payable = sum((b.payable_amount or ZERO for b in bills), ZERO)

    pos_qs = (
        PurchaseOrder.objects.filter(
            company=order.company,
            source_job_work_order=order,
            is_deleted=False,
        )
        .select_related("supplier", "created_by", "approved_by")
        .prefetch_related("items__product", "items__uom")
        .order_by("-created_at", "-id")
    )
    purchase_orders = [_serialize_po_summary(po) for po in pos_qs]
    po_total = sum(
        (Decimal(str(p["grand_total"])) for p in purchase_orders if p["status"] != "cancelled"),
        ZERO,
    )
    if po_total > ZERO and total_billed_payable <= ZERO:
        rate_basis_label = "Linked Purchase Order"
    elif total_billed_payable > ZERO:
        rate_basis_label = "Approved Worker Bill"

    payments_qs = (
        JobWorkPayment.objects.filter(company=order.company)
        .filter(Q(job_order=order) | Q(bill_id__in=bill_ids))
        .select_related("worker", "bill", "payment_term", "recorded_by", "job_order")
        .distinct()
        .order_by("-payment_date", "-id")
    )
    payments = list(payments_qs)
    posted_payments = [p for p in payments if p.status == JobWorkPayment.STATUS_POSTED]

    advance_paid = sum((p.total_settled for p in posted_payments if p.bill_id is None), ZERO)
    bill_installments_paid = sum((p.total_settled for p in posted_payments if p.bill_id is not None), ZERO)
    total_paid = advance_paid + bill_installments_paid

    terms = list(
        order.payment_terms.filter(is_deleted=False)
        .select_related("worker")
        .order_by("sequence", "id")
    )
    planned_terms_total = sum((t.planned_amount or ZERO for t in terms), ZERO)

    # Effective contract/payable basis: highest of billed, earned net, linked PO, estimated cost, or planned terms
    contract_total = max(total_billed_payable, earned_net_payable, po_total, estimated_value, planned_terms_total)
    balance_payable = max(ZERO, contract_total - total_paid)
    bill_balance_due = sum((b.balance_amount for b in bills), ZERO)

    order_qty_base = order.qty_for_job_work or ZERO
    suggested_unit_rate = (
        (contract_total / order_qty_base)
        if order_qty_base > ZERO and contract_total > ZERO
        else ZERO
    )

    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "job_work_mode": order.job_work_mode,
        "summary": {
            "estimated_value": float(estimated_value),
            "earned_gross": float(earned_gross),
            "earned_net_payable": float(earned_net_payable),
            "po_total": float(po_total),
            "planned_terms_total": float(planned_terms_total),
            "billed_gross": float(billed_gross),
            "shortage_deductions": float(shortage_deductions),
            "gst_total": float(gst_total),
            "tds_total": float(tds_total),
            "total_billed_payable": float(total_billed_payable),
            "contract_total": float(contract_total),
            "suggested_unit_rate": round(float(suggested_unit_rate), 4),
            "rate_basis_label": rate_basis_label,
            "advance_paid": float(advance_paid),
            "bill_installments_paid": float(bill_installments_paid),
            "total_paid": float(total_paid),
            "balance_payable": float(balance_payable),
            "bill_balance_due": float(bill_balance_due),
            "payment_progress_pct": (
                round(min(100.0, float((total_paid / contract_total) * 100)), 1)
                if contract_total > ZERO
                else 0.0
            ),
        },
        "payable_breakdown": payable_breakdown,
        "purchase_orders": purchase_orders,
        "terms": terms,
        "bills": bills,
        "payments": payments,
    }


def get_worker_ledger(company, *, worker_id=None, date_from=None, date_to=None, user=None):
    """
    Party-wise & Work-Order-wise Accounts Ledger for Job Work:
    - Summaries per worker (Total Billed, Advances, Installments Paid, Outstanding Balance)
    - Work-Order-wise grouped statements (click a work order to see its full bill & payment division)
    - Chronological Debit/Credit statement (Bills vs Multi-Term Payments with running balance)
    """
    from apps.core.client_access import can_view_client_details

    show_client = True if user is None else can_view_client_details(user, company)

    bills_qs = (
        JobWorkBill.objects.filter(company=company)
        .exclude(status__in=[JobWorkBill.STATUS_CANCELLED, JobWorkBill.STATUS_DRAFT])
        .select_related("worker")
        .prefetch_related(
            "lines__assignment__stage__job_order__product",
            "lines__assignment__stage__job_order__sales_order__customer",
        )
    )
    payments_qs = (
        JobWorkPayment.objects.filter(company=company, status=JobWorkPayment.STATUS_POSTED)
        .select_related(
            "worker",
            "bill",
            "job_order__product",
            "job_order__sales_order__customer",
            "payment_term",
        )
    )

    if worker_id:
        bills_qs = bills_qs.filter(worker_id=worker_id)
        payments_qs = payments_qs.filter(worker_id=worker_id)
    if date_from:
        bills_qs = bills_qs.filter(bill_date__gte=date_from)
        payments_qs = payments_qs.filter(payment_date__gte=date_from)
    if date_to:
        bills_qs = bills_qs.filter(bill_date__lte=date_to)
        payments_qs = payments_qs.filter(payment_date__lte=date_to)

    bills = list(bills_qs)
    payments = list(payments_qs)

    worker_map = {}

    def _slot(w):
        if not w:
            return None
        if w.id not in worker_map:
            worker_map[w.id] = {
                "worker_id": w.id,
                "worker_name": w.name,
                "worker_code": w.worker_code,
                "phone": w.phone,
                "total_billed": ZERO,
                "bill_payments": ZERO,
                "advance_paid": ZERO,
                "total_paid": ZERO,
                "outstanding_balance": ZERO,
                "bills_count": 0,
                "payments_count": 0,
            }
        return worker_map[w.id]

    order_meta = {}

    def _remember_order(o):
        if not o or o.id in order_meta:
            return
        customer = ""
        if show_client:
            customer = (
                o.sales_order.customer.name
                if o.sales_order_id and o.sales_order.customer_id
                else "Direct / Force Order"
            )
        order_meta[o.id] = {
            "order_id": o.id,
            "order_number": o.order_number,
            "job_work_mode": o.job_work_mode,
            "product_name": o.product.name if o.product_id else "",
            "customer_name": customer,
            "order_date": str(o.order_date) if o.order_date else None,
            "due_date": str(o.due_date) if o.due_date else None,
            "order_status": o.status,
            "order_status_display": o.get_status_display(),
        }

    entries = []
    for b in bills:
        slot = _slot(b.worker)
        if slot:
            slot["total_billed"] += b.payable_amount or ZERO
            slot["bills_count"] += 1
        bill_orders = []
        seen_oids = set()
        for ln in b.lines.all():
            if ln.assignment_id:
                jo = ln.assignment.stage.job_order
                if jo.id not in seen_oids:
                    seen_oids.add(jo.id)
                    bill_orders.append(jo)
                    _remember_order(jo)
        primary_order = bill_orders[0] if bill_orders else None
        order_nums = sorted({o.order_number for o in bill_orders})
        entries.append(
            {
                "id": f"bill-{b.id}",
                "record_id": b.id,
                "bill_id": b.id,
                "entry_type": "bill",
                "date": str(b.bill_date),
                "ref_number": b.bill_number,
                "worker_id": b.worker_id,
                "worker_name": b.worker.name,
                "order_id": primary_order.id if primary_order else None,
                "order_number": ", ".join(order_nums) if order_nums else None,
                "product_name": primary_order.product.name if primary_order and primary_order.product_id else "",
                "job_work_mode": primary_order.job_work_mode if primary_order else "",
                "description": f"Worker Bill ({b.get_status_display()})",
                "payment_mode": "",
                "payment_reference": "",
                "amount": float(b.payable_amount or ZERO),
                "tds_amount": float(b.tds_amount or ZERO),
                "credit": float(b.payable_amount or ZERO),
                "debit": 0.0,
                "sort_key": (str(b.bill_date), 0, b.id),
            }
        )

    for p in payments:
        settled = p.total_settled
        slot = _slot(p.worker)
        if slot:
            if p.bill_id:
                slot["bill_payments"] += settled
            else:
                slot["advance_paid"] += settled
            slot["total_paid"] += settled
            slot["payments_count"] += 1
        jo = p.job_order
        if not jo and p.bill_id:
            first_line = p.bill.lines.select_related(
                "assignment__stage__job_order__product",
                "assignment__stage__job_order__sales_order__customer",
            ).first()
            if first_line and first_line.assignment_id:
                jo = first_line.assignment.stage.job_order
        if jo:
            _remember_order(jo)
        entries.append(
            {
                "id": f"pay-{p.id}",
                "record_id": p.id,
                "bill_id": p.bill_id,
                "entry_type": "payment",
                "date": str(p.payment_date),
                "ref_number": p.payment_number,
                "worker_id": p.worker_id,
                "worker_name": p.worker.name if p.worker_id else "Internal / Direct",
                "order_id": jo.id if jo else None,
                "order_number": jo.order_number if jo else None,
                "product_name": jo.product.name if jo and jo.product_id else "",
                "job_work_mode": jo.job_work_mode if jo else "",
                "description": (
                    f"{p.term_label or p.get_payment_type_display()}"
                    + (f" ({p.bill.bill_number})" if p.bill_id else " (Advance)")
                ),
                "payment_mode": p.payment_mode,
                "payment_reference": p.payment_reference,
                "amount": float(p.amount or ZERO),
                "tds_amount": float(p.tds_amount or ZERO),
                "credit": 0.0,
                "debit": float(settled),
                "sort_key": (str(p.payment_date), 1, p.id),
            }
        )

    entries.sort(key=lambda e: e["sort_key"])
    running = 0.0
    for e in entries:
        running = round(running + e["credit"] - e["debit"], 2)
        e["running_balance"] = running
        del e["sort_key"]

    # Group entries Work-Order-wise with per-order running balances & totals
    wo_groups = {}
    for e in entries:
        oid = e["order_id"]
        key = oid if oid is not None else "unlinked"
        if key not in wo_groups:
            meta = order_meta.get(oid) if oid is not None else None
            wo_groups[key] = {
                "order_id": oid,
                "order_number": meta["order_number"] if meta else (e["order_number"] or "General / Unlinked"),
                "job_work_mode": meta["job_work_mode"] if meta else "",
                "product_name": meta["product_name"] if meta else "",
                "customer_name": meta["customer_name"] if meta else "",
                "order_date": meta["order_date"] if meta else None,
                "due_date": meta["due_date"] if meta else None,
                "order_status": meta["order_status"] if meta else "",
                "order_status_display": meta["order_status_display"] if meta else "",
                "workers_set": set(),
                "total_billed": 0.0,
                "total_paid": 0.0,
                "advance_paid": 0.0,
                "balance_payable": 0.0,
                "bills_count": 0,
                "payments_count": 0,
                "entries": [],
                "_running": 0.0,
            }
        g = wo_groups[key]
        if e["worker_name"]:
            g["workers_set"].add(e["worker_name"])
        g["total_billed"] = round(g["total_billed"] + e["credit"], 2)
        g["total_paid"] = round(g["total_paid"] + e["debit"], 2)
        if e["entry_type"] == "bill":
            g["bills_count"] += 1
        else:
            g["payments_count"] += 1
            if not e["bill_id"]:
                g["advance_paid"] = round(g["advance_paid"] + e["debit"], 2)
        g["_running"] = round(g["_running"] + e["credit"] - e["debit"], 2)
        g["entries"].append({**e, "order_running_balance": g["_running"]})

    work_orders_summary = []
    for g in wo_groups.values():
        g["balance_payable"] = round(g["total_billed"] - g["total_paid"], 2)
        g["workers"] = sorted(g["workers_set"])
        g["entries_count"] = len(g["entries"])
        del g["workers_set"]
        del g["_running"]
        work_orders_summary.append(g)
    work_orders_summary.sort(key=lambda x: (x["order_number"] == "General / Unlinked", x["order_number"]), reverse=False)

    workers_summary = []
    for s in sorted(worker_map.values(), key=lambda x: x["worker_name"].lower()):
        outstanding = s["total_billed"] - s["total_paid"]
        workers_summary.append(
            {
                "worker_id": s["worker_id"],
                "worker_name": s["worker_name"],
                "worker_code": s["worker_code"],
                "phone": s["phone"],
                "total_billed": float(s["total_billed"]),
                "bill_payments": float(s["bill_payments"]),
                "advance_paid": float(s["advance_paid"]),
                "total_paid": float(s["total_paid"]),
                "outstanding_balance": float(outstanding),
                "bills_count": s["bills_count"],
                "payments_count": s["payments_count"],
            }
        )

    total_billed = round(sum(w["total_billed"] for w in work_orders_summary), 2)
    total_paid = round(sum(w["total_paid"] for w in work_orders_summary), 2)
    advance_paid = round(sum(w["advance_paid"] for w in work_orders_summary), 2)
    totals = {
        "total_billed": total_billed,
        "total_paid": total_paid,
        "advance_paid": advance_paid,
        "outstanding_balance": round(total_billed - total_paid, 2),
    }
    return {
        "totals": totals,
        "workers": workers_summary,
        "work_orders": work_orders_summary,
        "entries": entries,
    }


@transaction.atomic
def cancel_bill(company, bill_id, user, reason=""):
    bill = JobWorkBill.objects.select_for_update().filter(company=company, pk=bill_id).first()
    if not bill:
        raise ValidationError("Bill not found.")
    if bill.status in (JobWorkBill.STATUS_PAID, JobWorkBill.STATUS_PARTIALLY_PAID):
        raise ValidationError(
            "A bill with recorded payments cannot be cancelled. Cancel its payment entries first."
        )
    if bill.status == JobWorkBill.STATUS_CANCELLED:
        raise ValidationError("Bill is already cancelled.")
    bill.status = JobWorkBill.STATUS_CANCELLED
    bill.cancel_reason = (reason or "")[:255]
    bill.updated_by = user
    bill.save(update_fields=["status", "cancel_reason", "updated_by", "updated_at"])
    return bill


def get_dashboard_analytics(company, user=None, date_from=None, date_to=None, job_work_mode=None):
    """Comprehensive Job Work Control Tower KPIs, stage pipeline, daily trend charts, and worker/member scorecards."""
    from datetime import date, timedelta
    from ..permissions import is_company_admin

    today = timezone.localdate()

    def _parse_d(val):
        if not val:
            return None
        if isinstance(val, date):
            return val
        try:
            return date.fromisoformat(str(val))
        except ValueError:
            return None

    d_from = _parse_d(date_from)
    d_to = _parse_d(date_to)
    mode_filter = (job_work_mode or "").strip().lower()
    if mode_filter not in (JobWorkOrder.MODE_EXTERNAL, JobWorkOrder.MODE_INTERNAL):
        mode_filter = None

    orders_qs = JobWorkOrder.objects.filter(company=company)
    is_admin = True if user is None else is_company_admin(user, company)
    allowed_order_ids = None
    if not is_admin:
        orders_qs = orders_qs.filter(
            Q(assigned_members=user) | Q(warehouse_members=user) | Q(manager_members=user)
        ).distinct()
        allowed_order_ids = list(orders_qs.values_list("id", flat=True))

    if d_from:
        orders_qs = orders_qs.filter(order_date__gte=d_from)
    if d_to:
        orders_qs = orders_qs.filter(order_date__lte=d_to)

    # Mode split across the full date/user scope so the top 2-option cards always show both counts
    external_orders_count = orders_qs.filter(job_work_mode=JobWorkOrder.MODE_EXTERNAL).count()
    internal_orders_count = orders_qs.filter(job_work_mode=JobWorkOrder.MODE_INTERNAL).count()

    if mode_filter:
        orders_qs = orders_qs.filter(job_work_mode=mode_filter)
        mode_ids = list(orders_qs.values_list("id", flat=True))
        allowed_order_ids = mode_ids

    order_counts = {
        row["status"]: row["c"] for row in orders_qs.values("status").annotate(c=Count("id"))
    }
    forced_orders_count = orders_qs.filter(is_forced_order=True).count()
    overdue_orders = orders_qs.filter(
        status__in=[JobWorkOrder.STATUS_PENDING, JobWorkOrder.STATUS_IN_PROGRESS],
        due_date__lt=today,
    ).count()

    assignments_qs = JobWorkAssignment.objects.filter(
        stage__job_order__company=company
    ).exclude(status=JobWorkAssignment.STATUS_CANCELLED)
    if allowed_order_ids is not None:
        assignments_qs = assignments_qs.filter(stage__job_order_id__in=allowed_order_ids)
    if d_from:
        assignments_qs = assignments_qs.filter(assigned_date__gte=d_from)
    if d_to:
        assignments_qs = assignments_qs.filter(assigned_date__lte=d_to)

    active_assignments_qs = assignments_qs.filter(
        status__in=[JobWorkAssignment.STATUS_OPEN, JobWorkAssignment.STATUS_PARTIAL]
    )
    active_assignments_count = active_assignments_qs.count()
    overdue_assignments_qs = active_assignments_qs.filter(due_date__lt=today).select_related(
        "worker", "job_type", "stage__category", "stage__job_order"
    )
    overdue_assignments_count = overdue_assignments_qs.count()

    total_assigned = assignments_qs.aggregate(t=Sum("assigned_qty"))["t"] or ZERO

    issues_qs = JobWorkIssue.objects.filter(company=company)
    receipts_qs = JobWorkStageReceipt.objects.filter(company=company)
    shortages_qs = JobWorkShortage.objects.filter(
        assignment__stage__job_order__company=company, is_waived=False
    )
    bills_qs = JobWorkBill.objects.filter(company=company).exclude(status=JobWorkBill.STATUS_CANCELLED)
    dc_qs = JobWorkChallan.objects.filter(company=company, job_work_order__isnull=False)

    if allowed_order_ids is not None:
        issues_qs = issues_qs.filter(assignment__stage__job_order_id__in=allowed_order_ids)
        receipts_qs = receipts_qs.filter(assignment__stage__job_order_id__in=allowed_order_ids)
        shortages_qs = shortages_qs.filter(assignment__stage__job_order_id__in=allowed_order_ids)
        bills_qs = bills_qs.filter(lines__assignment__stage__job_order_id__in=allowed_order_ids).distinct()
        dc_qs = dc_qs.filter(job_work_order_id__in=allowed_order_ids)

    if d_from:
        issues_qs = issues_qs.filter(issue_date__gte=d_from)
        receipts_qs = receipts_qs.filter(receipt_date__gte=d_from)
        shortages_qs = shortages_qs.filter(shortage_date__gte=d_from)
        bills_qs = bills_qs.filter(bill_date__gte=d_from)
        dc_qs = dc_qs.filter(dc_date__gte=d_from)
    if d_to:
        issues_qs = issues_qs.filter(issue_date__lte=d_to)
        receipts_qs = receipts_qs.filter(receipt_date__lte=d_to)
        shortages_qs = shortages_qs.filter(shortage_date__lte=d_to)
        bills_qs = bills_qs.filter(bill_date__lte=d_to)
        dc_qs = dc_qs.filter(dc_date__lte=d_to)

    receipt_agg = receipts_qs.aggregate(
        good=Sum("good_qty"),
        waste=Sum("waste_qty"),
        rejected=Sum("rejected_qty"),
        damaged=Sum("damaged_qty"),
        missing=Sum("missing_qty"),
    )
    total_good = receipt_agg["good"] or ZERO
    total_waste = receipt_agg["waste"] or ZERO
    total_rejected = receipt_agg["rejected"] or ZERO
    total_damaged = receipt_agg["damaged"] or ZERO
    total_missing = receipt_agg["missing"] or ZERO
    pending_receipt_qty = max(ZERO, total_assigned - total_good - total_damaged - total_missing)

    total_output = total_good + total_waste + total_rejected + total_damaged + total_missing
    overall_yield_pct = round(float((total_good / total_output) * 100), 2) if total_output > ZERO else 100.0

    unbilled_receipts_count = receipts_qs.exclude(
        bill_lines__bill__status__in=[
            JobWorkBill.STATUS_DRAFT,
            JobWorkBill.STATUS_APPROVED,
            JobWorkBill.STATUS_PARTIALLY_PAID,
            JobWorkBill.STATUS_PAID,
        ]
    ).count()

    draft_bills_payable = (
        bills_qs.filter(status=JobWorkBill.STATUS_DRAFT).aggregate(t=Sum("payable_amount"))["t"] or ZERO
    )
    open_approved_agg = bills_qs.filter(
        status__in=[JobWorkBill.STATUS_APPROVED, JobWorkBill.STATUS_PARTIALLY_PAID]
    ).aggregate(payable=Sum("payable_amount"), paid=Sum("paid_amount"))
    approved_bills_payable = max(
        ZERO, (open_approved_agg["payable"] or ZERO) - (open_approved_agg["paid"] or ZERO)
    )
    paid_bills_total = (
        bills_qs.filter(
            status__in=[JobWorkBill.STATUS_PARTIALLY_PAID, JobWorkBill.STATUS_PAID]
        ).aggregate(t=Sum("paid_amount"))["t"]
        or ZERO
    )
    total_shortage_deduction = shortages_qs.aggregate(t=Sum("deduction_amount"))["t"] or ZERO
    linked_delivery_challans = dc_qs.count()

    # Stage pipeline breakdown by category
    categories = JobWorkCategory.objects.filter(company=company, is_active=True).order_by("sequence")
    stage_pipeline = []
    for cat in categories:
        st_qs = JobWorkStage.objects.filter(
            job_order__company=company,
            category=cat,
        ).exclude(job_order__status=JobWorkOrder.STATUS_CANCELLED)
        if allowed_order_ids is not None:
            st_qs = st_qs.filter(job_order_id__in=allowed_order_ids)
        if d_from:
            st_qs = st_qs.filter(job_order__order_date__gte=d_from)
        if d_to:
            st_qs = st_qs.filter(job_order__order_date__lte=d_to)
        stage_pipeline.append(
            {
                "category_id": cat.id,
                "category_name": cat.name,
                "category_code": cat.code,
                "sequence": cat.sequence,
                "ready": st_qs.filter(status=JobWorkStage.STATUS_READY).count(),
                "in_progress": st_qs.filter(status=JobWorkStage.STATUS_IN_PROGRESS).count(),
                "completed": st_qs.filter(status=JobWorkStage.STATUS_COMPLETED).count(),
                "planned_qty": st_qs.filter(
                    status__in=[JobWorkStage.STATUS_READY, JobWorkStage.STATUS_IN_PROGRESS]
                ).aggregate(t=Sum("planned_qty"))["t"]
                or ZERO,
            }
        )

    # Worker performance scorecard
    worker_rows = []
    worker_stats = (
        assignments_qs.values("worker_id", "worker__name", "worker__worker_code")
        .annotate(
            total_assignments=Count("id"),
            active_assignments=Count(
                "id", filter=Q(status__in=[JobWorkAssignment.STATUS_OPEN, JobWorkAssignment.STATUS_PARTIAL])
            ),
            assigned_qty=Sum("assigned_qty"),
        )
        .order_by("-assigned_qty")[:15]
    )
    for ws in worker_stats:
        wid = ws["worker_id"]
        w_rec = receipts_qs.filter(assignment__worker_id=wid).aggregate(
            good=Sum("good_qty"),
            waste=Sum("waste_qty"),
            rejected=Sum("rejected_qty"),
        )
        g = w_rec["good"] or ZERO
        w = w_rec["waste"] or ZERO
        rej = w_rec["rejected"] or ZERO
        tot = g + w + rej
        y_pct = round(float((g / tot) * 100), 2) if tot > ZERO else 100.0
        billed = bills_qs.filter(worker_id=wid).aggregate(t=Sum("payable_amount"))["t"] or ZERO
        shortage_amt = shortages_qs.filter(assignment__worker_id=wid).aggregate(t=Sum("deduction_amount"))["t"] or ZERO
        worker_rows.append(
            {
                "worker_id": wid,
                "worker_name": ws["worker__name"],
                "worker_code": ws["worker__worker_code"],
                "total_assignments": ws["total_assignments"],
                "active_assignments": ws["active_assignments"],
                "assigned_qty": ws["assigned_qty"] or ZERO,
                "good_qty": g,
                "waste_qty": w,
                "rejected_qty": rej,
                "pending_qty": max(ZERO, (ws["assigned_qty"] or ZERO) - g),
                "yield_percent": y_pct,
                "shortage_deduction": shortage_amt,
                "total_billed": billed,
            }
        )

    overdue_items = [
        {
            "id": a.id,
            "order_id": a.stage.job_order_id,
            "order_number": a.stage.job_order.order_number,
            "stage_name": a.stage.category.name,
            "worker_name": a.worker.name,
            "job_type_name": a.job_type.name,
            "assigned_qty": a.assigned_qty,
            "assigned_date": a.assigned_date,
            "due_date": a.due_date,
            "days_overdue": (today - a.due_date).days if a.due_date else 0,
            "status": a.status,
        }
        for a in overdue_assignments_qs.order_by("due_date")[:10]
    ]

    # Date-wise trend (up to 14 daily buckets ending at d_to or today)
    end_day = d_to or today
    start_day = d_from or (end_day - timedelta(days=13))
    if (end_day - start_day).days > 30:
        start_day = end_day - timedelta(days=30)
    if start_day > end_day:
        start_day = end_day

    order_by_day = {
        r["order_date"]: r["c"]
        for r in orders_qs.filter(order_date__range=(start_day, end_day))
        .values("order_date")
        .annotate(c=Count("id"))
    }
    receipt_by_day = {
        r["receipt_date"]: (r["c"], r["good"] or ZERO)
        for r in receipts_qs.filter(receipt_date__range=(start_day, end_day))
        .values("receipt_date")
        .annotate(c=Count("id"), good=Sum("good_qty"))
    }
    issue_by_day = {
        r["issue_date"]: r["c"]
        for r in issues_qs.filter(issue_date__range=(start_day, end_day))
        .values("issue_date")
        .annotate(c=Count("id"))
    }

    daily_trend = []
    cur = start_day
    while cur <= end_day:
        rec_count, rec_good = receipt_by_day.get(cur, (0, ZERO))
        daily_trend.append(
            {
                "date": cur.isoformat(),
                "label": cur.strftime("%d %b"),
                "orders": order_by_day.get(cur, 0),
                "issues": issue_by_day.get(cur, 0),
                "receipts": rec_count,
                "good_qty": float(rec_good),
            }
        )
        cur += timedelta(days=1)

    # Team member allocation workload (visible to Super Admin / Company Admin)
    member_workload = []
    if is_admin:
        from django.contrib.auth import get_user_model

        UserModel = get_user_model()
        member_rows = (
            UserModel.objects.filter(allocated_jobwork_orders__in=orders_qs)
            .annotate(
                total_orders=Count("allocated_jobwork_orders", filter=Q(allocated_jobwork_orders__in=orders_qs), distinct=True),
                in_progress_orders=Count(
                    "allocated_jobwork_orders",
                    filter=Q(
                        allocated_jobwork_orders__in=orders_qs,
                        allocated_jobwork_orders__status__in=[
                            JobWorkOrder.STATUS_PENDING,
                            JobWorkOrder.STATUS_IN_PROGRESS,
                        ],
                    ),
                    distinct=True,
                ),
                completed_orders=Count(
                    "allocated_jobwork_orders",
                    filter=Q(
                        allocated_jobwork_orders__in=orders_qs,
                        allocated_jobwork_orders__status=JobWorkOrder.STATUS_COMPLETED,
                    ),
                    distinct=True,
                ),
                overdue_orders=Count(
                    "allocated_jobwork_orders",
                    filter=Q(
                        allocated_jobwork_orders__in=orders_qs,
                        allocated_jobwork_orders__status__in=[
                            JobWorkOrder.STATUS_PENDING,
                            JobWorkOrder.STATUS_IN_PROGRESS,
                        ],
                        allocated_jobwork_orders__due_date__lt=today,
                    ),
                    distinct=True,
                ),
            )
            .order_by("-total_orders")[:12]
        )
        for m in member_rows:
            member_workload.append(
                {
                    "user_id": m.id,
                    "username": m.username,
                    "name": m.get_full_name() or m.username,
                    "total_orders": m.total_orders,
                    "in_progress_orders": m.in_progress_orders,
                    "completed_orders": m.completed_orders,
                    "overdue_orders": m.overdue_orders,
                }
            )

    return {
        "is_admin_scope": is_admin,
        "job_work_mode": mode_filter,
        "date_from": d_from.isoformat() if d_from else None,
        "date_to": d_to.isoformat() if d_to else None,
        "orders": {
            "total": sum(order_counts.values()),
            "external": external_orders_count,
            "internal": internal_orders_count,
            "pending": order_counts.get(JobWorkOrder.STATUS_PENDING, 0),
            "in_progress": order_counts.get(JobWorkOrder.STATUS_IN_PROGRESS, 0),
            "completed": order_counts.get(JobWorkOrder.STATUS_COMPLETED, 0),
            "cancelled": order_counts.get(JobWorkOrder.STATUS_CANCELLED, 0),
            "overdue": overdue_orders,
            "forced": forced_orders_count,
        },
        "operations": {
            "active_assignments": active_assignments_count,
            "overdue_assignments": overdue_assignments_count,
            "pending_receipt_qty": pending_receipt_qty,
            "total_good_qty": total_good,
            "total_waste_qty": total_waste,
            "total_rejected_qty": total_rejected,
            "total_damaged_qty": total_damaged,
            "total_missing_qty": total_missing,
            "overall_yield_percent": overall_yield_pct,
            "unbilled_receipts_count": unbilled_receipts_count,
            "draft_bills_payable": draft_bills_payable,
            "approved_bills_payable": approved_bills_payable,
            "paid_bills_total": paid_bills_total,
            "total_shortage_deduction": total_shortage_deduction,
            "linked_delivery_challans": linked_delivery_challans,
        },
        "stage_pipeline": stage_pipeline,
        "worker_scorecard": worker_rows,
        "overdue_assignments": overdue_items,
        "daily_trend": daily_trend,
        "member_workload": member_workload,
    }

