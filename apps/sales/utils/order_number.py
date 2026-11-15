from django.utils import timezone


def generate_sales_order_number(model):
    date_str = timezone.now().strftime("%Y%m%d")
    prefix = f"PI-{date_str}-"

    last = (
        model.all_objects
        .filter(order_number__startswith=prefix)
        .order_by("-order_number")
        .values_list("order_number", flat=True)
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
