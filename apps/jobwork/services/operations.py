"""Posting services for the operational job-work flow.

All stock changes are atomic and happen only once, when an issue/receipt is
created.  This keeps an audit trail in StockLedgerEntry and avoids the old
spreadsheet problem where a receipt could be entered without stock changing.
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.inventory.models import Stock, StockLedgerEntry
from apps.bom.models import BOM
from ..models import (ItemRollSpec, JobWorkAssignment, JobWorkBill, JobWorkBillLine,
    JobWorkIssue, JobWorkIssueLine, JobWorkJobSheet, JobWorkJobSheetLine,
    JobWorkShortage, JobWorkStageReceipt)
from .job_order import log

ZERO = Decimal("0")


def _decimal(value, field):
    try:
        value = Decimal(str(value))
    except Exception as exc:
        raise ValidationError({field: "Enter a valid number."}) from exc
    if value < ZERO:
        raise ValidationError({field: "Cannot be negative."})
    return value


@transaction.atomic
def assign(stage, worker, job_type, qty, rate, user, due_date=None, notes=""):
    qty, rate = _decimal(qty, "assigned_qty"), _decimal(rate, "rate")
    if stage.status not in ("ready", "in_progress"):
        raise ValidationError("Only the currently ready stage can be assigned.")
    if worker.company_id != stage.job_order.company_id or job_type.company_id != stage.job_order.company_id:
        raise ValidationError("Worker and work type must belong to this company.")
    if job_type.category_id != stage.category_id or not worker.categories.filter(pk=stage.category_id).exists():
        raise ValidationError("This worker/type cannot perform this stage.")
    assigned = stage.assignments.exclude(status="cancelled").aggregate(total=Sum("assigned_qty"))["total"] or ZERO
    if assigned + qty > stage.planned_qty:
        raise ValidationError({"assigned_qty": "Assignments cannot exceed the planned quantity."})
    row = JobWorkAssignment.objects.create(stage=stage, worker=worker, job_type=job_type,
        assigned_qty=qty, rate=rate, due_date=due_date, notes=notes)
    if stage.status == "ready":
        stage.status = "in_progress"; stage.save(update_fields=["status", "updated_at"])
    log(stage.job_order, "worker_assigned", f"{qty} assigned to {worker.name}.", user, stage)
    return row


@transaction.atomic
def issue(company, assignment, warehouse, lines, user, issue_date, remarks=""):
    if assignment.stage.job_order.company_id != company.id or assignment.status == "cancelled":
        raise ValidationError("Invalid assignment.")
    issue = JobWorkIssue.objects.create(company=company, assignment=assignment, warehouse=warehouse,
        issue_date=issue_date, remarks=remarks, posted_by=user)
    for row in lines:
        row["qty"] = _decimal(row["qty"], "qty")
        row["rolls_issued"] = _decimal(row["rolls_issued"], "rolls_issued")
        row["pullers_issued"] = _decimal(row["pullers_issued"], "pullers_issued")
        row["deduction_rate"] = _decimal(row["deduction_rate"], "deduction_rate")
        stock = Stock.objects.select_for_update().filter(company=company, warehouse=warehouse,
            product=row["product"], uom=row["uom"]).first()
        if not stock or stock.quantity < row["qty"]:
            raise ValidationError({"lines": f"Insufficient stock for {row['product'].name}."})
        stock.quantity -= row["qty"]; stock.save(update_fields=["quantity"])
        JobWorkIssueLine.objects.create(issue=issue, **row)
        StockLedgerEntry.objects.create(company=company, product=row["product"], warehouse=warehouse,
            uom=row["uom"], quantity_out=row["qty"], transaction_type="CONSUMPTION",
            reference=f"Job work issue {issue.issue_number}", created_by=user)
    issue.posted_at = timezone.now(); issue.save(update_fields=["posted_at"])
    log(assignment.stage.job_order, "material_issued", f"{issue.issue_number} issued to {assignment.worker.name}.", user, assignment.stage)
    return issue


@transaction.atomic
def receive(company, assignment, warehouse, output_product, uom, good_qty, waste_qty,
            rejected_qty, rolls_used, pullers_used, user, receipt_date, remarks=""):
    good_qty, waste_qty, rejected_qty = (_decimal(good_qty, "good_qty"), _decimal(waste_qty, "waste_qty"), _decimal(rejected_qty, "rejected_qty"))
    rolls_used, pullers_used = _decimal(rolls_used, "rolls_used"), _decimal(pullers_used, "pullers_used")
    if assignment.stage.job_order.company_id != company.id:
        raise ValidationError("Invalid assignment.")
    already = assignment.receipts.aggregate(total=Sum("good_qty"))["total"] or ZERO
    if already + good_qty > assignment.assigned_qty:
        raise ValidationError({"good_qty": "Received quantity cannot exceed assigned quantity."})
    receipt = JobWorkStageReceipt.objects.create(company=company, assignment=assignment, warehouse=warehouse,
        output_product=output_product, uom=uom, good_qty=good_qty, waste_qty=waste_qty,
        rejected_qty=rejected_qty, rolls_used=rolls_used, pullers_used=pullers_used,
        receipt_date=receipt_date, remarks=remarks, received_by=user)
    stock, _ = Stock.objects.select_for_update().get_or_create(company=company, warehouse=warehouse,
        product=output_product, uom=uom, defaults={"quantity": ZERO})
    stock.quantity += good_qty; stock.save(update_fields=["quantity"])
    StockLedgerEntry.objects.create(company=company, product=output_product, warehouse=warehouse, uom=uom,
        quantity_in=good_qty, transaction_type="GRN", reference=f"Job work receipt {receipt.receipt_number}", created_by=user)
    for line in assignment.issues.prefetch_related("lines").all():
        for material in line.lines.all():
            used = rolls_used if material.rolls_issued else (pullers_used if material.pullers_issued else material.qty)
            issued = material.rolls_issued or material.pullers_issued or material.qty
            shortage = max(ZERO, issued - used)
            if shortage:
                JobWorkShortage.objects.create(assignment=assignment, receipt=receipt, material_name=material.product.name,
                    issued_qty=issued, used_qty=used, shortage_qty=shortage, deduction_rate=material.deduction_rate,
                    deduction_amount=shortage * material.deduction_rate)
    received = already + good_qty
    assignment.status = "received" if received == assignment.assigned_qty else "partial"
    assignment.save(update_fields=["status", "updated_at"])
    log(assignment.stage.job_order, "material_received", f"{receipt.receipt_number}: {good_qty} received from {assignment.worker.name}.", user, assignment.stage)
    return receipt


@transaction.atomic
def generate_job_sheet(stage, cut_length_inches, user):
    cut_length_inches = _decimal(cut_length_inches, "cut_length_inches")
    order = stage.job_order
    bom = BOM.objects.filter(company=order.company, item=order.product, is_active=True, is_deleted=False).prefetch_related("bom_items").first()
    if not bom:
        raise ValidationError("No active BOM exists for the finished item.")
    spec = ItemRollSpec.objects.filter(company=order.company, product=order.product).first()
    if not spec:
        raise ValidationError("Set the item's inches-per-roll in Job Work Masters first.")
    qty = stage.planned_qty or order.qty_for_job_work
    total_inches = qty * cut_length_inches
    rolls = total_inches / spec.inches_per_roll
    sheet, _ = JobWorkJobSheet.objects.update_or_create(stage=stage, defaults={"bom": bom,
        "cut_length_inches": cut_length_inches, "total_inches": total_inches, "inches_per_roll": spec.inches_per_roll,
        "rolls_required": rolls, "extra_percent": spec.extra_percent,
        "rolls_with_extra": rolls * (Decimal("1") + spec.extra_percent / Decimal("100")), "generated_by": user})
    sheet.lines.all().delete()
    JobWorkJobSheetLine.objects.bulk_create([JobWorkJobSheetLine(job_sheet=sheet, product=l.raw_material,
        uom=l.uom, qty_per_unit=l.weight_grams, required_qty=l.weight_grams * qty) for l in bom.bom_items.all()])
    log(order, "job_sheet_generated", f"Cutting job sheet generated from {bom.bom_code}.", user, stage)
    return sheet


@transaction.atomic
def make_bill(company, worker, receipt_ids, user, bill_date, remarks=""):
    receipts = list(JobWorkStageReceipt.objects.select_related("assignment__worker").filter(company=company,
        assignment__worker=worker, pk__in=receipt_ids).exclude(bill_lines__isnull=False))
    if not receipts or len(receipts) != len(set(receipt_ids)):
        raise ValidationError("Select unbilled receipts belonging to this worker.")
    bill = JobWorkBill.objects.create(company=company, worker=worker, bill_date=bill_date, remarks=remarks)
    gross = deduction = ZERO
    for r in receipts:
        amount = r.good_qty * r.assignment.rate
        d = r.shortages.aggregate(total=Sum("deduction_amount"))["total"] or ZERO
        JobWorkBillLine.objects.create(bill=bill, assignment=r.assignment, receipt=r, qty=r.good_qty,
            rate=r.assignment.rate, amount=amount, deduction=d)
        gross += amount; deduction += d
    bill.gross_amount, bill.deduction_amount, bill.payable_amount = gross, deduction, gross - deduction
    bill.save(update_fields=["gross_amount", "deduction_amount", "payable_amount"])
    return bill
