from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0002_salesorder_salesorderitem_and_more"),
        ("inventory", "0003_enterprise_inventory_flow"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesinvoiceitem",
            name="warehouse",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="inventory.warehouse",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoiceitem",
            name="department",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="inventory.department",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoiceitem",
            name="num_boxes",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="salesinvoiceitem",
            name="customer_product_code",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name="salesinvoiceitem",
            name="customer_po_number",
            field=models.CharField(blank=True, max_length=100),
        ),
    ]
