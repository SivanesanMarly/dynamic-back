from django.db import transaction
from apps.inventory.models import Stock, DepartmentStock, StockLedgerEntry


class StockService:

    @staticmethod
    @transaction.atomic
    def issue_to_department(
        company,
        warehouse,
        department,
        product,
        qty,
        uom,
        user,
        reference
    ):

        # Reduce warehouse stock
        warehouse_stock = Stock.objects.select_for_update().get(
            company=company,
            warehouse=warehouse,
            product=product,
            uom=uom
        )

        if warehouse_stock.quantity < qty:
            raise Exception("Insufficient stock")

        warehouse_stock.quantity -= qty
        warehouse_stock.save()

        # Add department stock
        dept_stock, _ = DepartmentStock.objects.get_or_create(
            company=company,
            department=department,
            product=product,
            uom=uom,
            defaults={"quantity": 0}
        )

        dept_stock.quantity += qty
        dept_stock.save()

        # Ledger Entry
        StockLedgerEntry.objects.create(
            company=company,
            product=product,
            warehouse=warehouse,
            quantity_out=qty,
            uom=uom,
            reference=reference,
            created_by=user
        )


    @staticmethod
    @transaction.atomic
    def finished_goods_inward(
        company,
        warehouse,
        department,
        product,
        qty,
        uom,
        user,
        reference
    ):

        # Add finished goods stock
        finished_stock, _ = Stock.objects.get_or_create(
            company=company,
            warehouse=warehouse,
            product=product,
            uom=uom,
            defaults={"quantity": 0}
        )

        finished_stock.quantity += qty
        finished_stock.save()

        # Ledger Entry
        StockLedgerEntry.objects.create(
            company=company,
            product=product,
            warehouse=warehouse,
            quantity_in=qty,
            uom=uom,
            reference=reference,
            created_by=user
        )

    @staticmethod
    @transaction.atomic
    def return_from_department(
        company,
        warehouse,
        department,
        product,
        qty,
        uom,
        user,
        reference
    ):

        dept_stock = DepartmentStock.objects.select_for_update().get(
            company=company,
            department=department,
            product=product,
            uom=uom
        )

        if dept_stock.quantity < qty:
            raise Exception("Department stock insufficient")

        dept_stock.quantity -= qty
        dept_stock.save()

        warehouse_stock, _ = Stock.objects.get_or_create(
            company=company,
            warehouse=warehouse,
            product=product,
            uom=uom,
            defaults={"quantity": 0}
        )

        warehouse_stock.quantity += qty
        warehouse_stock.save()

        StockLedgerEntry.objects.create(
            company=company,
            product=product,
            warehouse=warehouse,
            quantity_in=qty,
            uom=uom,
            reference=reference,
            created_by=user
        )