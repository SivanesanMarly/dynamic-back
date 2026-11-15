from django.db.models import Max
from django.utils import timezone

def generate_purchase_invoice_number(model):
    year = timezone.now().year
    prefix = f"PI_{year}_"

    last_invoice = (
        model.objects
        .filter(invoice_number__startswith=prefix)
        .aggregate(max_no=Max("invoice_number"))
        .get("max_no")
    )

    if last_invoice:
        last_seq = int(last_invoice.split("_")[-1])
        next_seq = last_seq + 1
    else:
        next_seq = 1

    return f"{prefix}{str(next_seq).zfill(5)}"
