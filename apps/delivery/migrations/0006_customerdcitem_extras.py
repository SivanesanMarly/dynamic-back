from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delivery", "0005_partial_dispatch_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="customerdcitem",
            name="num_boxes",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="customerdcitem",
            name="customer_product_code",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name="customerdcitem",
            name="customer_po_number",
            field=models.CharField(blank=True, max_length=100),
        ),
    ]
