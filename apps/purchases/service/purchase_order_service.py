from django.core.mail import EmailMessage, get_connection
from django.template.loader import render_to_string
from django.conf import settings
from apps.purchases.models import PurchaseOrder
from apps.purchases.serializers import PurchaseOrderSerializer
import logging

logger = logging.getLogger(__name__)

class PurchaseOrderService:
    @staticmethod
    def send_po_email(po: PurchaseOrder, recipient_emails: list[str], template="po_email.html", request=None) -> None:
        """
        Send a purchase order email with HTML content using explicit SMTP connection.
        """
        if not recipient_emails:
            raise ValueError("recipient_emails cannot be empty")

        # Serialize PO
        serializer = PurchaseOrderSerializer(po, context={"request": request})
        po_data = serializer.data

        # Render HTML template
        html_content = render_to_string(template, {"po": po_data})

        # ✅ Get company email
        company_email = None
        if po.company and po.company.email:
            company_email = po.company.email

        # Use explicit SMTP connection
        try:
            connection = get_connection(
                backend='django.core.mail.backends.smtp.EmailBackend',
                host=settings.EMAIL_HOST,
                port=settings.EMAIL_PORT,
                username=settings.EMAIL_HOST_USER,
                password=settings.EMAIL_HOST_PASSWORD,
                use_tls=settings.EMAIL_USE_TLS,
                use_ssl=settings.EMAIL_USE_SSL,
                fail_silently=False,
            )
            email = EmailMessage(
                subject=f"Purchase Order {po.order_number}",
                body=html_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=recipient_emails,
                cc=[company_email] if company_email else [],  # ✅ CC added here
                connection=connection
            )
            email.content_subtype = "html"

            email.send(fail_silently=False)
            logger.info(f"✅ Purchase Order email sent to {recipient_emails}")
        except Exception as e:
            logger.error(f"❌ Failed to send PO email: {e}", exc_info=True)
            raise