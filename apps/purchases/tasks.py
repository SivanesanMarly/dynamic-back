from celery import shared_task


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_po_email_task(self, po_id: int, recipient_emails: list[str], template: str | None = None):
    """Send PO email asynchronously so the API response returns immediately."""
    try:
        from apps.purchases.models import PurchaseOrder
        from apps.purchases.service.purchase_order_service import PurchaseOrderService

        po = PurchaseOrder.objects.select_related("supplier", "company").prefetch_related(
            "items__product", "items__uom"
        ).get(pk=po_id)

        PurchaseOrderService.send_po_email(
            po=po,
            recipient_emails=recipient_emails,
            template=template,
            request=None,
        )
    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=2, default_retry_delay=30)
def export_tally_task(self, invoice_ids: list[int]):
    """Generate Tally export Excel in the background and store it for download."""
    try:
        from apps.purchases.models import PurchaseInvoice
        from apps.purchases.service.tally_export_service import export_purchase_tally_format

        invoices = PurchaseInvoice.objects.filter(pk__in=invoice_ids)
        return export_purchase_tally_format(invoices)
    except Exception as exc:
        raise self.retry(exc=exc)
