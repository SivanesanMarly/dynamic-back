# Generated manually for Job Work Order -> Purchase Order link

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("jobwork", "0011_receipt_damaged_missing_tracking"),
        ("purchases", "0038_add_source_proforma_invoice"),
    ]

    operations = [
        migrations.AlterField(
            model_name="purchaseorder",
            name="source",
            field=models.CharField(
                choices=[
                    ("manual", "Manual"),
                    ("sales_order", "Sales Order"),
                    ("proforma_invoice", "Proforma Invoice"),
                    ("job_work", "Job Work Order"),
                ],
                default="manual",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="purchaseorder",
            name="source_job_work_order",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="purchase_orders",
                to="jobwork.jobworkorder",
            ),
        ),
    ]
