from django.utils import timezone


def generate_po_number(company, financial_year):
    from apps.purchases.models import PurchaseOrder

    prefix = (company.company_prefix or "CO").upper()

    if financial_year:
        start_yy = str(financial_year.start_date.year)[2:]
        end_yy = str(financial_year.end_date.year)[2:]
        fy_code = f"{start_yy}-{end_yy}"
    else:
        year = timezone.now().year
        fy_code = f"{str(year)[2:]}-{str(year + 1)[2:]}"

    number_prefix = f"{prefix}/PO/{fy_code}/"

    last = (
        PurchaseOrder.all_objects
        .filter(order_number__startswith=number_prefix)
        .order_by("-id")
        .values_list("order_number", flat=True)
        .first()
    )

    if last:
        try:
            seq = int(last.rsplit("/", 1)[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1

    return f"{number_prefix}{seq}"
