from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("jobwork", "0010_jobworkorder_warehouse"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobworkstagereceipt",
            name="damaged_qty",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                help_text="Damaged / defective out-product pieces returned by worker (not added to good stock).",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="jobworkstagereceipt",
            name="missing_qty",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                help_text="Missing / short-returned out-product pieces not received from worker.",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="jobworkstagereceipt",
            name="damage_deduction_rate",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                help_text="Optional deduction rate (₹/unit) applied per damaged piece.",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="jobworkstagereceipt",
            name="missing_deduction_rate",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                help_text="Optional deduction rate (₹/unit) applied per missing piece.",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="jobworkstagereceipt",
            name="damage_notes",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
