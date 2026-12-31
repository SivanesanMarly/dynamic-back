from decimal import Decimal
from django.db import migrations, models


def backfill_yield_fields(apps, schema_editor):
    BOMItem = apps.get_model("bom", "BOMItem")
    for item in BOMItem.objects.all():
        wg = item.weight_grams or Decimal("1")
        if wg > 0 and wg < Decimal("0.1"):
            # Fractional per-piece quantity (e.g. 0.0033 ROLL/pc) -> express practically as 1 unit -> N pieces
            item.input_qty = Decimal("1")
            item.output_pieces = (Decimal("1") / wg).quantize(Decimal("0.01"))
        else:
            item.input_qty = wg.quantize(Decimal("0.0001"))
            item.output_pieces = Decimal("1")
        item.wastage_percent = Decimal("0")
        item.save(update_fields=["input_qty", "output_pieces", "wastage_percent"])


class Migration(migrations.Migration):

    dependencies = [
        ("bom", "0006_add_customers_to_bom"),
    ]

    operations = [
        migrations.AddField(
            model_name="bomitem",
            name="input_qty",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("1"),
                help_text="Practical input quantity of this raw material (e.g. 1 ROLL, 1 KG, 1 PCS).",
                max_digits=14,
            ),
        ),
        migrations.AddField(
            model_name="bomitem",
            name="output_pieces",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("1"),
                help_text="Number of finished pieces produced from input_qty (e.g. 308 pcs from 1 ROLL).",
                max_digits=14,
            ),
        ),
        migrations.AddField(
            model_name="bomitem",
            name="wastage_percent",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                help_text="Optional cutting/process wastage buffer percentage (e.g. 5.00 for 5%).",
                max_digits=6,
            ),
        ),
        migrations.AlterField(
            model_name="bomitem",
            name="uom",
            field=models.CharField(
                default="g",
                help_text="Unit of measure code (e.g. ROLL, PCS, KG, MTR, g).",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="bomitem",
            name="weight_grams",
            field=models.DecimalField(
                decimal_places=6,
                help_text="Exact consumption of this raw material per 1 finished piece (in uom).",
                max_digits=16,
            ),
        ),
        migrations.RunPython(backfill_yield_fields, migrations.RunPython.noop),
    ]
