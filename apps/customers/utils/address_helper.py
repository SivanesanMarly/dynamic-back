from apps.customers.models import CustomerAddress


def get_default_address(customer, address_type):
    return CustomerAddress.objects.filter(
        customer=customer,
        address_type=address_type,
        is_default=True
    ).first()


def get_all_addresses(customer, address_type=None):
    qs = CustomerAddress.objects.filter(customer=customer)
    if address_type:
        qs = qs.filter(address_type=address_type)
    return qs


def set_default_address(address):
    CustomerAddress.objects.filter(
        customer=address.customer,
        address_type=address.address_type,
        is_default=True
    ).update(is_default=False)
    address.is_default = True
    address.save(update_fields=["is_default"])
    return address


def format_address(address):
    if not address:
        return ""
    parts = [
        address.name,
        address.address_line1,
        address.address_line2,
        f"{address.city}, {address.state}",
        address.country,
        f"PIN: {address.postal_code}" if address.postal_code else "",
        f"GST: {address.gst_no}" if address.gst_no else "",
    ]
    return "\n".join([p for p in parts if p])
