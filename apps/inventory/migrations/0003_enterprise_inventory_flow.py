# inventory/migrations/0003_enterprise_inventory_flow.py
#
# Comprehensive migration for the enterprise inventory upgrade.
# Creates: Department, DepartmentStock, StockMovement, EmployeeDepartmentAccess,
#          GRNEntry, StockTransfer, StockTransferItem.
# Alters:  Warehouse (adds code, updates unique),
#          StockLedgerEntry (adds department, transaction_type, unit_price, etc.)
#          Stock (upgrades decimal precision).
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

def populate_warehouse_codes(apps, schema_editor):
    Warehouse = apps.get_model("inventory", "Warehouse")

    for warehouse in Warehouse.objects.all():
        warehouse.code = f"WH{warehouse.id}"
        warehouse.save(update_fields=["code"])

class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0002_stockledgerentry_created_by"),
        ("product",   "0002_productimage_productsample_productsampleimage"),
        ("companies", "0004_company_is_default"),
        ("suppliers", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # ── 1. Add Warehouse.code ─────────────────────────────────────────────
        migrations.AddField(
            model_name="warehouse",
            name="code",
            field=models.CharField(max_length=50, default=""),
            preserve_default=False,
        ),
        migrations.RunPython(populate_warehouse_codes),
        # Remove old global unique on Warehouse.name and add per-company ones
        migrations.AlterField(
            model_name="warehouse",
            name="name",
            field=models.CharField(max_length=255),
        ),
        migrations.AlterUniqueTogether(
            name="warehouse",
            unique_together={("company", "name"), ("company", "code")},
        ),
        migrations.AddIndex(
            model_name="warehouse",
            index=models.Index(fields=["company", "is_deleted"], name="warehouses_co_del_idx"),
        ),

        # ── 2. Create Department (fresh — not previously migrated) ────────────
        migrations.CreateModel(
            name="Department",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_active",  models.BooleanField(default=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=150)),
                ("code", models.CharField(max_length=50)),
                ("company", models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_created_by", to=settings.AUTH_USER_MODEL)),
                ("deleted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_deleted_by", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_updated_by", to=settings.AUTH_USER_MODEL)),
                ("warehouse", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="departments", to="inventory.warehouse")),
            ],
            options={"db_table": "departments"},
        ),
        migrations.AlterUniqueTogether(
            name="department",
            unique_together={("company", "warehouse", "code"), ("company", "warehouse", "name")},
        ),
        migrations.AddIndex(
            model_name="department",
            index=models.Index(fields=["company", "warehouse"], name="depts_co_wh_idx"),
        ),

        # ── 3. Create DepartmentStock (fresh) ─────────────────────────────────
        migrations.CreateModel(
            name="DepartmentStock",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.DecimalField(decimal_places=4, default=0, max_digits=15)),
                ("company",    models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("department", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="inventory.department")),
                ("product",    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.product")),
                ("uom",        models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.unitofmeasure")),
                ("warehouse",  models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="inventory.warehouse")),
            ],
            options={"db_table": "department_stock"},
        ),
        migrations.AlterUniqueTogether(
            name="departmentstock",
            unique_together={("company", "warehouse", "department", "product", "uom")},
        ),

        # ── 4. Create StockMovement (fresh — used by stock_service.py) ────────
        migrations.CreateModel(
            name="StockMovement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_active",     models.BooleanField(default=True)),
                ("is_deleted",    models.BooleanField(default=False)),
                ("deleted_at",    models.DateTimeField(blank=True, null=True)),
                ("created_at",    models.DateTimeField(auto_now_add=True)),
                ("updated_at",    models.DateTimeField(auto_now=True)),
                ("movement_type", models.CharField(choices=[
                    ("PURCHASE_IN", "Purchase Inward"),
                    ("ISSUE_TO_DEPT", "Issue To Department"),
                    ("RETURN_FROM_DEPT", "Return From Department"),
                    ("FG_INWARD", "Finished Goods Inward"),
                    ("ADJUSTMENT", "Adjustment"),
                ], max_length=50)),
                ("quantity",      models.DecimalField(decimal_places=4, max_digits=15)),
                ("company",           models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("created_by",        models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_created_by", to=settings.AUTH_USER_MODEL)),
                ("deleted_by",        models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_deleted_by", to=settings.AUTH_USER_MODEL)),
                ("from_department",   models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="movement_from_dept", to="inventory.department")),
                ("from_warehouse",    models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="movement_from_wh", to="inventory.warehouse")),
                ("product",           models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.product")),
                ("to_department",     models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="movement_to_dept", to="inventory.department")),
                ("to_warehouse",      models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="movement_to_wh", to="inventory.warehouse")),
                ("updated_by",        models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_updated_by", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "stock_movements"},
        ),

        # ── 5. EmployeeDepartmentAccess ────────────────────────────────────────
        migrations.CreateModel(
            name="EmployeeDepartmentAccess",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("can_view",   models.BooleanField(default=True)),
                ("can_create", models.BooleanField(default=False)),
                ("can_edit",   models.BooleanField(default=False)),
                ("can_report", models.BooleanField(default=False)),
                ("granted_at", models.DateTimeField(auto_now_add=True)),
                ("company",     models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("department",  models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="user_access", to="inventory.department")),
                ("granted_by",  models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="dept_access_granted", to=settings.AUTH_USER_MODEL)),
                ("user",        models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="dept_access", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "employee_department_access"},
        ),
        migrations.AlterUniqueTogether(
            name="employeedepartmentaccess",
            unique_together={("user", "department")},
        ),
        migrations.AddIndex(
            model_name="employeedepartmentaccess",
            index=models.Index(fields=["user", "company"], name="emp_dept_acc_user_co_idx"),
        ),

        # ── 6. Stock — upgrade decimal precision and add index ────────────────
        migrations.AlterField(
            model_name="stock",
            name="quantity",
            field=models.DecimalField(decimal_places=4, default=0, max_digits=15),
        ),
        migrations.AddIndex(
            model_name="stock",
            index=models.Index(fields=["warehouse", "product"], name="stock_wh_prod_idx"),
        ),

        # ── 7. GRNEntry ────────────────────────────────────────────────────────
        migrations.CreateModel(
            name="GRNEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_active",   models.BooleanField(default=True)),
                ("is_deleted",  models.BooleanField(default=False)),
                ("deleted_at",  models.DateTimeField(blank=True, null=True)),
                ("created_at",  models.DateTimeField(auto_now_add=True)),
                ("updated_at",  models.DateTimeField(auto_now=True)),
                ("grn_number",  models.CharField(max_length=50)),
                ("batch_lot",   models.CharField(blank=True, max_length=100)),
                ("qty",         models.DecimalField(decimal_places=4, max_digits=15)),
                ("net_weight",  models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True)),
                ("grn_price",   models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True)),
                ("total_value", models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True)),
                ("entry_date",  models.DateField()),
                ("batch",      models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="product.productbatch")),
                ("company",    models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_created_by", to=settings.AUTH_USER_MODEL)),
                ("deleted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_deleted_by", to=settings.AUTH_USER_MODEL)),
                ("department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="inventory.department")),
                ("product",    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.product")),
                ("supplier",   models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="suppliers.supplier")),
                ("uom",        models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.unitofmeasure")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_updated_by", to=settings.AUTH_USER_MODEL)),
                ("warehouse",  models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="inventory.warehouse")),
            ],
            options={"db_table": "grn_entries"},
        ),
        migrations.AddIndex(model_name="grnentry", index=models.Index(fields=["company", "warehouse", "department"], name="grn_entries_co_wh_dept_idx")),
        migrations.AddIndex(model_name="grnentry", index=models.Index(fields=["company", "entry_date"], name="grn_entries_co_date_idx")),
        migrations.AddIndex(model_name="grnentry", index=models.Index(fields=["grn_number"], name="grn_entries_grn_no_idx")),

        # ── 8. StockTransfer ────────────────────────────────────────────────────
        migrations.CreateModel(
            name="StockTransfer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_active",       models.BooleanField(default=True)),
                ("is_deleted",      models.BooleanField(default=False)),
                ("deleted_at",      models.DateTimeField(blank=True, null=True)),
                ("created_at",      models.DateTimeField(auto_now_add=True)),
                ("updated_at",      models.DateTimeField(auto_now=True)),
                ("transfer_number", models.CharField(editable=False, max_length=50, unique=True)),
                ("transfer_type",   models.CharField(choices=[("DEPT_TO_WH", "Department to Warehouse"), ("WH_TO_DEPT", "Warehouse to Department")], max_length=20)),
                ("transfer_date",   models.DateField()),
                ("remarks",         models.TextField(blank=True)),
                ("status",          models.CharField(choices=[("pending", "Pending"), ("completed", "Completed"), ("cancelled", "Cancelled")], default="pending", max_length=20)),
                ("company",          models.ForeignKey(editable=False, on_delete=django.db.models.deletion.CASCADE, related_name="%(class)ss", to="companies.company")),
                ("created_by",       models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_created_by", to=settings.AUTH_USER_MODEL)),
                ("deleted_by",       models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_deleted_by", to=settings.AUTH_USER_MODEL)),
                ("from_department",  models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="transfers_out", to="inventory.department")),
                ("to_department",    models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="transfers_in",  to="inventory.department")),
                ("updated_by",       models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="%(class)s_updated_by", to=settings.AUTH_USER_MODEL)),
                ("warehouse",        models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="transfers", to="inventory.warehouse")),
            ],
            options={"db_table": "stock_transfers"},
        ),
        migrations.AddIndex(model_name="stocktransfer", index=models.Index(fields=["company", "status"], name="stock_transfers_co_status_idx")),
        migrations.AddIndex(model_name="stocktransfer", index=models.Index(fields=["company", "transfer_date"], name="stock_transfers_co_date_idx")),

        # ── 9. StockTransferItem ─────────────────────────────────────────────────
        migrations.CreateModel(
            name="StockTransferItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity",   models.DecimalField(decimal_places=4, max_digits=15)),
                ("net_weight", models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True)),
                ("product",    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.product")),
                ("transfer",   models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="items", to="inventory.stocktransfer")),
                ("uom",        models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="product.unitofmeasure")),
            ],
            options={"db_table": "stock_transfer_items"},
        ),
        migrations.AlterUniqueTogether(
            name="stocktransferitem",
            unique_together={("transfer", "product", "uom")},
        ),

        # ── 10. StockLedgerEntry — new fields ────────────────────────────────────
        migrations.AddField(
            model_name="stockledgerentry",
            name="department",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="inventory.department"),
        ),
        migrations.AddField(
            model_name="stockledgerentry",
            name="transaction_type",
            field=models.CharField(
                choices=[
                    ("GRN", "GRN Receipt"), ("TRANSFER_IN", "Transfer In"),
                    ("TRANSFER_OUT", "Transfer Out"), ("ADJUSTMENT", "Adjustment"),
                    ("CONSUMPTION", "Consumption"), ("RETURN", "Return"), ("DAMAGE", "Damage"),
                ],
                db_index=True, default="GRN", max_length=20,
            ),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="stockledgerentry",
            name="transaction_type",
            field=models.CharField(
                choices=[
                    ("GRN", "GRN Receipt"), ("TRANSFER_IN", "Transfer In"),
                    ("TRANSFER_OUT", "Transfer Out"), ("ADJUSTMENT", "Adjustment"),
                    ("CONSUMPTION", "Consumption"), ("RETURN", "Return"), ("DAMAGE", "Damage"),
                ],
                db_index=True, default="GRN", max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="stockledgerentry",
            name="unit_price",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=15, null=True),
        ),
        migrations.AddField(
            model_name="stockledgerentry",
            name="transaction_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stockledgerentry",
            name="batch",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AlterField(
            model_name="stockledgerentry",
            name="quantity_in",
            field=models.DecimalField(decimal_places=4, default=0, max_digits=15),
        ),
        migrations.AlterField(
            model_name="stockledgerentry",
            name="quantity_out",
            field=models.DecimalField(decimal_places=4, default=0, max_digits=15),
        ),
        migrations.AddIndex(model_name="stockledgerentry", index=models.Index(fields=["company", "warehouse", "product"], name="ledger_co_wh_prod_idx")),
        migrations.AddIndex(model_name="stockledgerentry", index=models.Index(fields=["company", "department"], name="ledger_co_dept_idx")),
        migrations.AddIndex(model_name="stockledgerentry", index=models.Index(fields=["company", "transaction_date"], name="ledger_co_date_idx")),
        migrations.AddIndex(model_name="stockledgerentry", index=models.Index(fields=["transaction_type"], name="ledger_tx_type_idx")),
    ]
