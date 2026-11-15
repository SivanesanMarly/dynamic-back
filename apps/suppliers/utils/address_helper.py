from apps.suppliers.models import SupplierAddress


def get_default_address(supplier, address_type):
    """
    Get default address by type (billing/shipping)
    """
    return SupplierAddress.objects.filter(
        supplier=supplier,
        address_type=address_type,
        is_default=True
    ).first()


def get_all_addresses(supplier, address_type=None):
    """
    Get all addresses (optionally filter by type)
    """
    qs = SupplierAddress.objects.filter(supplier=supplier)

    if address_type:
        qs = qs.filter(address_type=address_type)

    return qs


def set_default_address(address):
    """
    Set given address as default and unset others
    """
    SupplierAddress.objects.filter(
        supplier=address.supplier,
        address_type=address.address_type,
        is_default=True
    ).update(is_default=False)

    address.is_default = True
    address.save(update_fields=["is_default"])

    return address


def format_address(address):
    """
    Return formatted multi-line address (for invoices)
    """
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