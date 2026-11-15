"""
Dashboard-only analytics endpoints for the purchases app.

GET /api/purchases/dashboard/trends/?months=6
    Monthly Purchase Order value vs Purchase Invoice value (zero-filled).
"""
from datetime import date, datetime
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.purchases.models import PurchaseInvoice, PurchaseOrder

MAX_MONTHS = 24
_DEC = DecimalField(max_digits=18, decimal_places=2)


def _month_key(value):
    """TruncMonth may return date or datetime depending on the field type."""
    if isinstance(value, datetime):
        value = value.date()
    return (value.year, value.month)


def _shift_month(year: int, month: int, delta: int):
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


class PurchaseTrendView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # ── validate input ──────────────────────────────────────
        raw = request.query_params.get("months", "6")
        try:
            months = int(raw)
        except (TypeError, ValueError):
            return Response(
                {"detail": "'months' must be a whole number."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= months <= MAX_MONTHS:
            return Response(
                {"detail": f"'months' must be between 1 and {MAX_MONTHS}."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company = getattr(request, "company", None)
        if company is None:
            return Response(
                {"detail": "No company is associated with this request."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── month window (oldest → current) ─────────────────────
        today = timezone.localdate()
        buckets = [_shift_month(today.year, today.month, -i) for i in range(months - 1, -1, -1)]
        start = date(buckets[0][0], buckets[0][1], 1)

        # ── Purchase orders (value = Σ qty × rate; cancelled excluded) ──
        po_rows = (
            PurchaseOrder.objects.filter(company=company, order_date__gte=start)
            .exclude(status="cancelled")
            .annotate(month=TruncMonth("order_date"))
            .values("month")
            .annotate(
                count=Count("id", distinct=True),
                value=Coalesce(
                    Sum(F("items__quantity") * F("items__rate"), output_field=_DEC),
                    Decimal("0"),
                    output_field=_DEC,
                ),
            )
        )
        po_map = {_month_key(r["month"]): r for r in po_rows}

        # ── Purchase invoices (grand total; cancelled/rejected excluded) ──
        inv_rows = (
            PurchaseInvoice.objects.filter(company=company, invoice_date__gte=start)
            .exclude(status__in=["cancelled", "rejected"])
            .annotate(month=TruncMonth("invoice_date"))
            .values("month")
            .annotate(
                count=Count("id"),
                value=Coalesce(Sum("grand_total"), Decimal("0"), output_field=_DEC),
            )
        )
        inv_map = {_month_key(r["month"]): r for r in inv_rows}

        # ── zero-filled response ────────────────────────────────
        data = []
        for y, m in buckets:
            po = po_map.get((y, m))
            inv = inv_map.get((y, m))
            data.append(
                {
                    "month": f"{y}-{m:02d}",
                    "label": date(y, m, 1).strftime("%b %y"),
                    "po_count": po["count"] if po else 0,
                    "po_value": str((po["value"] if po else Decimal("0")).quantize(Decimal("0.01"))),
                    "invoice_count": inv["count"] if inv else 0,
                    "invoice_value": str((inv["value"] if inv else Decimal("0")).quantize(Decimal("0.01"))),
                }
            )

        return Response({"months": months, "results": data})