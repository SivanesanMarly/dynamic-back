from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0010_warehouse_warehouse_type"),
        ("jobwork", "0009_jobworkbill_paid_amount_alter_jobworkbill_status_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobworkorder",
            name="warehouse",
            field=models.ForeignKey(
                blank=True,
                help_text="Assigned Internal or External Warehouse for this Job Work Order.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="job_work_orders",
                to="inventory.warehouse",
            ),
        ),
    ]
