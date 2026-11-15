from django.core.mail import EmailMessage, get_connection
from django.template.loader import render_to_string
from django.conf import settings
from apps.sales.models import SalesOrder
from apps.sales.serializers import SalesOrderSerializer
import logging

logger = logging.getLogger(__name__)

ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
        'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
        'Seventeen', 'Eighteen', 'Nineteen']
TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def _group_words(n):
    parts = []
    if n >= 100:
        parts.append(ONES[n // 100] + ' Hundred')
        n %= 100
    if n >= 20:
        parts.append(TENS[n // 10] + (' ' + ONES[n % 10] if n % 10 else ''))
    elif n > 0:
        parts.append(ONES[n])
    return ' '.join(parts)


def amount_in_words(amount):
    amount = float(amount)
    rupees = int(amount)
    paise = round((amount - rupees) * 100)
    chunks = []
    crore = rupees // 10_000_000; rupees %= 10_000_000
    lakh  = rupees // 100_000;    rupees %= 100_000
    thou  = rupees // 1_000;      rupees %= 1_000
    if crore: chunks.append(_group_words(crore) + ' Crore')
    if lakh:  chunks.append(_group_words(lakh)  + ' Lakh')
    if thou:  chunks.append(_group_words(thou)  + ' Thousand')
    if rupees: chunks.append(_group_words(rupees))
    result = 'Rupees ' + (' '.join(chunks) if chunks else 'Zero')
    if paise:
        result += ' and ' + _group_words(paise) + ' Paise'
    return result + ' Only'


def _build_customer_address_lines(addr):
    lines = []
    if not addr:
        return lines
    if addr.address_line1: lines.append(addr.address_line1)
    if addr.address_line2: lines.append(addr.address_line2)
    city_state = ', '.join(filter(None, [addr.city, addr.state]))
    if city_state: lines.append(city_state)
    if addr.postal_code: lines.append(addr.postal_code)
    if addr.country: lines.append(addr.country)
    if addr.gst_no: lines.append(f'GST: {addr.gst_no}')
    return lines


class ProformaEmailService:
    @staticmethod
    def send_proforma_email(order: SalesOrder, recipient_emails: list, cc: list = None, note: str = '', request=None) -> None:
        if not recipient_emails:
            raise ValueError("recipient_emails cannot be empty")

        serializer = SalesOrderSerializer(order, context={"request": request})
        so_data = serializer.data

        # Pre-compute per-tax amounts for template
        sub_total = float(so_data.get('total_amount') or 0)
        tax_lines = []
        for t in so_data.get('tax_details', []):
            amt = sub_total * float(t['rate']) / 100
            tax_lines.append({**t, 'computed_amount': round(amt, 2)})

        # Company info
        company = order.company
        company_name = company.name if company else ''
        billing_addr = company.addresses.filter(type='billing', is_default=True).first() if company else None
        company_address_lines = []
        if billing_addr:
            if billing_addr.address_line1: company_address_lines.append(billing_addr.address_line1)
            if billing_addr.address_line2: company_address_lines.append(billing_addr.address_line2)
            city_state = ', '.join(filter(None, [billing_addr.city, billing_addr.state]))
            if city_state: company_address_lines.append(city_state)
            if billing_addr.postal_code: company_address_lines.append(billing_addr.postal_code)
            if billing_addr.country: company_address_lines.append(billing_addr.country)
            if billing_addr.gst_no: company_address_lines.append(f'GST: {billing_addr.gst_no}')

        # Customer addresses
        customer = order.customer
        cust_billing  = customer.addresses.filter(address_type='billing',  is_default=True).first() if customer else None
        cust_shipping = customer.addresses.filter(address_type='shipping', is_default=True).first() if customer else None
        billing_address_lines  = _build_customer_address_lines(cust_billing)
        shipping_address_lines = _build_customer_address_lines(cust_shipping)

        grand_total = float(so_data.get('grand_total') or sub_total)

        context = {
            'so': so_data,
            'company_name': company_name,
            'company_initial': company_name[0].upper() if company_name else 'C',
            'company_address_lines': company_address_lines,
            'billing_address_lines': billing_address_lines,
            'shipping_address_lines': shipping_address_lines,
            'tax_lines': tax_lines,
            'grand_total_words': amount_in_words(grand_total),
            'note': note,
        }

        html_content = render_to_string("proforma_email.html", context)

        # Use explicit cc list from request; fall back to company document email
        if cc is None:
            cc_email = None
            if company and company.email_proforma_invoice:
                cc_email = company.email_proforma_invoice
            elif company and company.email:
                cc_email = company.email
            cc = [cc_email] if cc_email else []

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
                subject=f"Proforma Invoice {order.order_number}",
                body=html_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=recipient_emails,
                cc=cc,
                connection=connection,
            )
            email.content_subtype = "html"
            email.send(fail_silently=False)
            logger.info(f"Proforma Invoice email sent to {recipient_emails}")
        except Exception as e:
            logger.error(f"Failed to send Proforma Invoice email: {e}", exc_info=True)
            raise

    @staticmethod
    def send_pi_email(pi, recipient_emails: list, cc: list = None, note: str = '', request=None) -> None:
        from apps.sales.serializers import ProformaInvoiceSerializer
        if not recipient_emails:
            raise ValueError("recipient_emails cannot be empty")

        pi_data = ProformaInvoiceSerializer(pi, context={"request": request}).data

        sub_total = float(pi_data.get('total_amount') or 0)
        tax_lines = []
        for t in pi_data.get('tax_details', []):
            amt = sub_total * float(t['rate']) / 100
            tax_lines.append({**t, 'computed_amount': round(amt, 2)})

        # Build template-compatible "so" dict from PI fields
        so = {
            'order_number':     pi_data.get('pi_number'),
            'customer_name':    pi_data.get('customer_name'),
            'customer_code':    pi_data.get('customer_code'),
            'order_date':       pi_data.get('pi_date'),
            'delivery_date':    pi_data.get('valid_until'),
            'status_display':   pi_data.get('status_display'),
            'items':            pi_data.get('items', []),
            'charges':          pi_data.get('charges', []),
            'total_amount':     pi_data.get('total_amount'),
            'grand_total':      pi_data.get('grand_total'),
            'remarks_customer': pi_data.get('remarks_customer'),
            'created_by_name':  pi_data.get('created_by_name'),
            'created_at':       pi_data.get('created_at'),
            'approved_by_name': None,
            'approved_at':      None,
            'approval_remarks': '',
        }

        company = pi.company
        company_name = company.name if company else ''
        billing_addr = company.addresses.filter(type='billing', is_default=True).first() if company else None
        company_address_lines = []
        if billing_addr:
            if billing_addr.address_line1: company_address_lines.append(billing_addr.address_line1)
            if billing_addr.address_line2: company_address_lines.append(billing_addr.address_line2)
            city_state = ', '.join(filter(None, [billing_addr.city, billing_addr.state]))
            if city_state: company_address_lines.append(city_state)
            if billing_addr.postal_code: company_address_lines.append(billing_addr.postal_code)
            if billing_addr.country: company_address_lines.append(billing_addr.country)
            if billing_addr.gst_no: company_address_lines.append(f'GST: {billing_addr.gst_no}')

        customer = pi.customer
        cust_billing  = customer.addresses.filter(address_type='billing',  is_default=True).first() if customer else None
        cust_shipping = customer.addresses.filter(address_type='shipping', is_default=True).first() if customer else None
        billing_address_lines  = _build_customer_address_lines(cust_billing)
        shipping_address_lines = _build_customer_address_lines(cust_shipping)

        grand_total = float(pi_data.get('grand_total') or sub_total)

        context = {
            'so': so,
            'company_name': company_name,
            'company_initial': company_name[0].upper() if company_name else 'C',
            'company_address_lines': company_address_lines,
            'billing_address_lines': billing_address_lines,
            'shipping_address_lines': shipping_address_lines,
            'tax_lines': tax_lines,
            'grand_total_words': amount_in_words(grand_total),
            'note': note,
        }

        html_content = render_to_string("proforma_email.html", context)

        if cc is None:
            cc_email = None
            if company and company.email_proforma_invoice:
                cc_email = company.email_proforma_invoice
            elif company and company.email:
                cc_email = company.email
            cc = [cc_email] if cc_email else []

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
                subject=f"Proforma Invoice {pi.pi_number}",
                body=html_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=recipient_emails,
                cc=cc,
                connection=connection,
            )
            email.content_subtype = "html"
            email.send(fail_silently=False)
            logger.info(f"Proforma Invoice {pi.pi_number} email sent to {recipient_emails}")
        except Exception as e:
            logger.error(f"Failed to send PI email {pi.pi_number}: {e}", exc_info=True)
            raise
