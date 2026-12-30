from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0009_grnentry_financial_year_stockopening_financial_year_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="warehouse",
            name="warehouse_type",
            field=models.CharField(
                choices=[
                    ("internal", "Internal Warehouse"),
                    ("external", "External Warehouse"),
                    ("both", "General (Internal & External)"),
                ],
                db_index=True,
                default="both",
                help_text="Internal = in-house factory store; External = outward job work/vendor hub; Both = general store.",
                max_length=12,
            ),
        ),
        migrations.AddIndex(
            model_name="warehouse",
            index=models.Index(
                fields=["company", "warehouse_type"],
                name="warehouses_company_6cb678_idx",
            ),
        ),
    ]
