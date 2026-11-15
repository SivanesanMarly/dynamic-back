import django.db.models.deletion
from django.db import migrations, models


def migrate_existing_to_tiers(apps, schema_editor):
    """Convert each existing SupplierRateMaster row into a single SupplierRateTier."""
    SupplierRateMaster = apps.get_model("supplier_rates", "SupplierRateMaster")
    SupplierRateTier = apps.get_model("supplier_rates", "SupplierRateTier")
    for master in SupplierRateMaster.objects.all():
        SupplierRateTier.objects.create(
            rate_master=master,
            uom=master.uom,
            from_qty=master.minimum_order_quantity,
            to_qty=None,
            rate=master.rate,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("supplier_rates", "0001_initial"),
        ("product", "0009_productcategory_prefix"),
    ]

    operations = [
        # 1. Create the new tier table
        migrations.CreateModel(
            name="SupplierRateTier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "rate_master",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="tiers",
                        to="supplier_rates.supplierratemaster",
                    ),
                ),
                (
                    "uom",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="supplier_rate_tiers",
                        to="product.unitofmeasure",
                    ),
                ),
                (
                    "from_qty",
                    models.DecimalField(
                        decimal_places=3,
                        help_text="Range start quantity (inclusive)",
                        max_digits=15,
                    ),
                ),
                (
                    "to_qty",
                    models.DecimalField(
                        blank=True,
                        decimal_places=3,
                        help_text="Range end quantity (inclusive). Null = open-ended.",
                        max_digits=15,
                        null=True,
                    ),
                ),
                (
                    "rate",
                    models.DecimalField(
                        decimal_places=4,
                        help_text="Price per unit in the given UOM for this qty range",
                        max_digits=15,
                    ),
                ),
            ],
            options={
                "db_table": "supplier_rate_tiers",
                "ordering": ["from_qty"],
            },
        ),
        # 2. Populate tiers from existing rate/uom/minimum_order_quantity
        migrations.RunPython(migrate_existing_to_tiers, migrations.RunPython.noop),
        # 3. Drop old fields from SupplierRateMaster
        migrations.RemoveField(model_name="supplierratemaster", name="rate"),
        migrations.RemoveField(model_name="supplierratemaster", name="uom"),
        migrations.RemoveField(model_name="supplierratemaster", name="minimum_order_quantity"),
    ]
