from django.core.mail import EmailMessage, get_connection
from django.conf import settings
import logging

logger = logging.getLogger(__name__)


def _amount_in_words(amount: float) -> str:
    ones = [
        '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
        'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
        'Seventeen', 'Eighteen', 'Nineteen',
    ]
    tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

    def _lt_1000(n):
        if n < 20:
            return ones[n]
        if n < 100:
            return tens[n // 10] + (' ' + ones[n % 10] if n % 10 else '')
        return ones[n // 100] + ' Hundred' + (' ' + _lt_1000(n % 100) if n % 100 else '')

    n = int(round(amount))
    if n == 0:
        return 'Zero Rupees Only'

    crore = n // 10_000_000
    lakh = (n % 10_000_000) // 100_000
    thousand = (n % 100_000) // 1_000
    rest = n % 1_000

    parts = []
    if crore:
        parts.append(_lt_1000(crore) + ' Crore')
    if lakh:
        parts.append(_lt_1000(lakh) + ' Lakh')
    if thousand:
        parts.append(_lt_1000(thousand) + ' Thousand')
    if rest:
        parts.append(_lt_1000(rest))

    return ' '.join(parts) + ' Rupees Only'


class PaymentDetailsService:
    @staticmethod
    def send_email(payment, recipient_emails: list, request=None) -> None:
        if not recipient_emails:
            raise ValueError("recipient_emails cannot be empty")

        invoice = payment.invoice
        company = invoice.company if invoice else None
        supplier = payment.supplier

        total = float(payment.amount) + float(payment.tds_amount or 0)
        tds = float(payment.tds_amount or 0)

        company_name = company.name if company else ''
        company_addr = ''
        if company:
            addr = getattr(company, 'billing_address', None)
            if addr:
                parts = [addr.address_line1]
                if getattr(addr, 'address_line2', ''):
                    parts.append(addr.address_line2)
                city_pin = addr.city + (f' - {addr.postal_code}' if getattr(addr, 'postal_code', '') else '')
                parts.append(city_pin)
                company_addr = ', '.join(parts)

        supplier_code = getattr(supplier, 'supplier_code', '')
        billing = supplier.addresses.filter(address_type='billing', is_default=True).first()
        supplier_city = billing.city if billing else ''

        payment_mode_label = payment.payment_mode.upper().replace('_', ' ')

        invoice_row = ''
        if invoice:
            gross = float(invoice.grand_total)
            net = gross - tds
            invoice_row = f"""
            <tr>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:center">1</td>
                <td style="border:1px solid #3333cc;padding:5px 10px">{invoice.invoice_number}</td>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:center">{invoice.invoice_date}</td>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:center">—</td>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:right">{gross:,.2f}</td>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:right">{tds:,.2f}</td>
                <td style="border:1px solid #3333cc;padding:5px 10px;text-align:right">{net:,.2f}</td>
            </tr>"""

        html = f"""
<!DOCTYPE html>
<html>
<body style="font-family:'Courier New',monospace;color:#00008B;font-size:13px;padding:32px;max-width:800px;margin:0 auto">

  <!-- Title -->
  <div style="text-align:center;margin-bottom:16px">
    <p style="font-size:16px;font-weight:bold;text-decoration:underline;margin:0">PAYMENT DETAILS</p>
    <p style="font-size:15px;font-weight:bold;margin:4px 0">{company_name}</p>
    <p style="margin:2px 0">{company_addr}</p>
  </div>

  <!-- Payer / Payee block -->
  <table style="width:100%;border-top:1px solid #3333cc;border-bottom:1px solid #3333cc;margin-bottom:16px">
    <tr>
      <td style="width:50%;vertical-align:top;padding:8px 12px">
        <div>Debit A/C</div>
        <div>{supplier_code}</div>
        <div style="font-weight:bold">{supplier.name}</div>
        <div>{supplier_city}</div>
      </td>
      <td style="width:50%;vertical-align:top;padding:8px 12px;border-left:1px solid #3333cc">
        <div>UTR No &nbsp;: {payment.reference_number or '—'}</div>
        <div>Date &nbsp;&nbsp;&nbsp;: {payment.payment_date}</div>
        <div>Bank Name : {payment_mode_label}</div>
        <div>Amount&nbsp;&nbsp;: Rs. {total:,.2f}</div>
      </td>
    </tr>
  </table>

  <!-- Invoice table -->
  <table style="width:100%;border-collapse:collapse;font-size:12px;margin-bottom:8px">
    <thead>
      <tr style="background:#E8E8FF">
        <th style="border:1px solid #3333cc;padding:5px 10px">SN</th>
        <th style="border:1px solid #3333cc;padding:5px 10px;text-align:left">Bill No</th>
        <th style="border:1px solid #3333cc;padding:5px 10px">Bill Date</th>
        <th style="border:1px solid #3333cc;padding:5px 10px">Tax</th>
        <th style="border:1px solid #3333cc;padding:5px 10px;text-align:right">Gross Amount</th>
        <th style="border:1px solid #3333cc;padding:5px 10px;text-align:right">TDS Amount</th>
        <th style="border:1px solid #3333cc;padding:5px 10px;text-align:right">Net Amount</th>
      </tr>
    </thead>
    <tbody>
      {invoice_row}
    </tbody>
  </table>

  <!-- Total row -->
  <table style="width:100%;border-collapse:collapse;margin-bottom:16px">
    <tr>
      <td style="border:1px solid #3333cc;padding:5px 10px;font-weight:bold">AGAINST BILL</td>
      <td style="border:1px solid #3333cc;padding:5px 10px;text-align:right;font-weight:bold">{total:,.2f}</td>
    </tr>
  </table>

  <p>Amt in Words: {_amount_in_words(total).upper()}</p>

  <div style="text-align:right;margin-top:40px;font-weight:bold">{company_name}</div>

</body>
</html>"""

        try:
            connection = get_connection(
                backend='django.core.mail.backends.smtp.EmailBackend',
                host=settings.EMAIL_HOST,
                port=settings.EMAIL_PORT,
                username=settings.EMAIL_HOST_USER,
                password=settings.EMAIL_HOST_PASSWORD,
                use_tls=settings.EMAIL_USE_TLS,
                use_ssl=getattr(settings, 'EMAIL_USE_SSL', False),
                fail_silently=False,
            )
            msg = EmailMessage(
                subject=f"Payment Details — {payment.reference_number or f'PAY-{payment.id}'}",
                body=html,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=recipient_emails,
                cc=[company.email] if company and getattr(company, 'email', None) else [],
                connection=connection,
            )
            msg.content_subtype = 'html'
            msg.send(fail_silently=False)
            logger.info(f"Payment details email sent to {recipient_emails} for payment {payment.id}")
        except Exception as e:
            logger.error(f"Failed to send payment details email: {e}", exc_info=True)
            raise
