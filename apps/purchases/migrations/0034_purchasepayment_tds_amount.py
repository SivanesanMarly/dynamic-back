from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("purchases", "0033_purchasepayment_debit_note_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchasepayment",
            name="tds_amount",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0.00"),
                help_text="TDS deducted at source (settles invoice but is not paid to vendor)",
                max_digits=15,
            ),
        ),
    ]
