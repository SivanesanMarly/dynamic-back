def generate_debit_note_number(model):
    last = model.objects.order_by("-id").first()
    next_id = 1 if not last else last.id + 1
    return f"DN-{next_id:05d}"
