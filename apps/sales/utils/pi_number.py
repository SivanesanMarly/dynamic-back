from django.utils import timezone


def generate_pi_number(model):
    now = timezone.now()
    fy_start = now.year if now.month >= 4 else now.year - 1
    prefix = f"PI/{fy_start}-{str(fy_start + 1)[-2:]}/"

    last = (
        model.all_objects
        .filter(pi_number__startswith=prefix)
        .order_by("-pi_number")
        .values_list("pi_number", flat=True)
        .first()
    )

    if last:
        try:
            next_seq = int(last.split("/")[-1]) + 1
        except (ValueError, IndexError):
            next_seq = 1
    else:
        next_seq = 1

    return f"{prefix}{str(next_seq).zfill(4)}"
