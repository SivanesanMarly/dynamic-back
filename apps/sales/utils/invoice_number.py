from django.utils import timezone


def generate_sales_invoice_number(model):
    date_str = timezone.now().strftime("%Y%m%d")
    prefix = f"SI-{date_str}-"

    last = (
        model.all_objects
        .filter(invoice_number__startswith=prefix)
        .order_by("-invoice_number")
        .values_list("invoice_number", flat=True)
        .first()
    )

    if last:
        try:
            next_seq = int(last.split("-")[-1]) + 1
        except (ValueError, IndexError):
            next_seq = 1
    else:
        next_seq = 1

    return f"{prefix}{str(next_seq).zfill(4)}"
