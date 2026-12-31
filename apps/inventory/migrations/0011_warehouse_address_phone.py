# Generated manually for Warehouse address, phone, and contact_person fields

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0010_warehouse_warehouse_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="warehouse",
            name="address",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="warehouse",
            name="contact_person",
            field=models.CharField(blank=True, max_length=150),
        ),
        migrations.AddField(
            model_name="warehouse",
            name="phone",
            field=models.CharField(blank=True, max_length=30),
        ),
    ]
