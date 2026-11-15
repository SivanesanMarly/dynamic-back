# purchases/utils/grn_number.py

def generate_grn_number(model):
    last = model.objects.order_by("-id").first()
    next_id = 1 if not last else last.id + 1
    return f"GRN-{next_id:05d}"
