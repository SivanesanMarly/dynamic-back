# purchases/migrations/0027_grn_department_and_item_fields.py
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("purchases", "0026_alter_goodsreceiptnoteitem_quantity_received_and_more"),
        ("inventory", "0003_enterprise_inventory_flow"),
    ]

    operations = [
        # Add department FK to GoodsReceiptNote
        migrations.AddField(
            model_name="goodsreceiptnote",
            name="department",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="grns",
                to="inventory.department",
            ),
        ),
        # Add net_weight to GRN item
        migrations.AddField(
            model_name="goodsreceiptnoteitem",
            name="net_weight",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True),
        ),
        # Add grn_price to GRN item
        migrations.AddField(
            model_name="goodsreceiptnoteitem",
            name="grn_price",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True),
        ),
        # Add batch_lot to GRN item
        migrations.AddField(
            model_name="goodsreceiptnoteitem",
            name="batch_lot",
            field=models.CharField(blank=True, max_length=100),
        ),
        # Upgrade quantity precision on GRN item (already decimal_places=3, go to 4)
        migrations.AlterField(
            model_name="goodsreceiptnoteitem",
            name="quantity_received",
            field=models.DecimalField(decimal_places=4, max_digits=15),
        ),
    ]
