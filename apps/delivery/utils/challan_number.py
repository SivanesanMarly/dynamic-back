from django.utils import timezone


def _next_seq(model, field_name, prefix):
    last = (
        model.all_objects
        .filter(**{f"{field_name}__startswith": prefix})
        .order_by(f"-{field_name}")
        .values_list(field_name, flat=True)
        .first()
    )
    if last:
        try:
            return int(last.split("-")[-1]) + 1
        except (ValueError, IndexError):
            return 1
    return 1


def generate_cdc_number(model):
    prefix = f"CDC-{timezone.now().strftime('%Y%m%d')}-"
    return f"{prefix}{str(_next_seq(model, 'dc_number', prefix)).zfill(4)}"


def generate_jwc_number(model):
    prefix = f"JWC-{timezone.now().strftime('%Y%m%d')}-"
    return f"{prefix}{str(_next_seq(model, 'dc_number', prefix)).zfill(4)}"


def generate_jwr_number(model):
    prefix = f"JWR-{timezone.now().strftime('%Y%m%d')}-"
    return f"{prefix}{str(_next_seq(model, 'receipt_number', prefix)).zfill(4)}"


def generate_transfer_number(model):
    prefix = f"ST-{timezone.now().strftime('%Y%m%d')}-"
    return f"{prefix}{str(_next_seq(model, 'transfer_number', prefix)).zfill(4)}"
