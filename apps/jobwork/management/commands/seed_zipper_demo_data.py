"""
Seed realistic Zipper Manufacturing ERP demo data (Tiruppur / Tamil Nadu industry).

Idempotent: safe to run on a fresh or existing DB. Creates:
  - Company, superuser admin, and 3 job-work team members (ravi.jw, priya.jw, karthik.jw)
  - 3 Warehouses, 5 UOMs, 12 Zipper raw & finished products with opening stock
  - Active BOMs and Item Roll Specs (open-end & close-end zip margins)
  - 4 Garment Exporter Customers & 3 Job Work Suppliers
  - 4 Job Work Categories, 8 Job Work Types, 5 Job Workers, Worker Rates
  - 7 Approved Sales Orders (6 with live Job Work Orders in all lifecycle states + 1 ready to plan)
  - Multi-date Worker Assignments, Outward Issue DCs, Linked Delivery Challans,
    Inward Receipt DCs, Cutting Job Sheets, Material Shortages (active & waived),
    and Worker Bills (Draft, Approved, Paid) so Overview Charts & Date Filters shine immediately.

Usage:
    python manage.py seed_zipper_demo_data
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounting.models import FinancialYear
from apps.bom.models import BOM, BOMItem
from apps.companies.models import Company
from apps.customers.models import Customer
from apps.delivery.models import JobWorkChallan, JobWorkItem
from apps.inventory.models import Department, Stock, Warehouse
from apps.jobwork.models import (
    ItemRollSpec,
    JobWorkAssignment,
    JobWorkCategory,
    JobWorkJobSheet,
    JobWorkOrder,
    JobWorkShortage,
    JobWorkType,
    JobWorker,
    JobWorkerRate,
)
from apps.jobwork.services import job_order as jw_order_svc
from apps.jobwork.services import operations as jw_ops
from apps.product.models import Product, ProductCategory, UnitOfMeasure
from apps.sales.models import SalesOrder, SalesOrderItem
from apps.suppliers.models import Supplier
from apps.users.models import Role, User, UserCompany, UserRole

D = Decimal


class Command(BaseCommand):
    help = "Seed realistic zipper manufacturing industry demo data across ERP & Job Work modules."

    @transaction.atomic
    def handle(self, *args, **options):
        today = timezone.localdate()

        # ── 1. Company & Users ─────────────────────────────────────────────
        company = Company.objects.filter(is_default=True, is_deleted=False).first()
        if not company:
            company = Company.objects.filter(is_deleted=False).first()
        if not company:
            company = Company.objects.create(
                name="DYNAMIC DOST",
                is_default=True,
                email="dispatch@dynamicdost.in",
                phone="9842211000",
                company_prefix="DD",
            )

        admin_user, _ = User.objects.get_or_create(
            username="admin",
            defaults={
                "email": "admin@dynamiczippers.in",
                "first_name": "Super",
                "last_name": "Admin",
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        if not admin_user.is_superuser:
            admin_user.is_superuser = True
            admin_user.is_staff = True
            admin_user.save(update_fields=["is_superuser", "is_staff"])
        if not admin_user.password:
            admin_user.set_password("Admin@12345")
            admin_user.save(update_fields=["password"])
        UserCompany.objects.get_or_create(user=admin_user, company=company, defaults={"is_owner": True})

        # Ensure jobwork permissions, 4 categories, and ERP roles exist
        call_command("seed_jobwork_masters", verbosity=0)
        call_command("seed_erp_access", verbosity=0)

        # Ensure an active Indian Financial Year exists so FinancialYearGate never blocks login
        fy_start_year = today.year if today.month >= 4 else today.year - 1
        fy_curr_name = f"FY {fy_start_year}-{str(fy_start_year + 1)[-2:]}"
        fy_prev_name = f"FY {fy_start_year - 1}-{str(fy_start_year)[-2:]}"
        FinancialYear.objects.get_or_create(
            company=company,
            name=fy_prev_name,
            defaults={
                "start_date": date(fy_start_year - 1, 4, 1),
                "end_date": date(fy_start_year, 3, 31),
                "is_current": False,
                "is_closed": False,
            },
        )
        fy_curr, _ = FinancialYear.objects.get_or_create(
            company=company,
            name=fy_curr_name,
            defaults={
                "start_date": date(fy_start_year, 4, 1),
                "end_date": date(fy_start_year + 1, 3, 31),
                "is_current": True,
                "is_closed": False,
            },
        )
        if not FinancialYear.objects.filter(company=company, is_current=True).exists():
            fy_curr.is_current = True
            fy_curr.save(update_fields=["is_current"])

        admin_role = Role.objects.filter(company=company, name__iexact="admin").first()
        if admin_role:
            UserRole.objects.get_or_create(user=admin_user, role=admin_role)

        jw_role = Role.objects.filter(company=company, name__iexact="jobwork").first()
        team_specs = [
            ("ravi.jw", "Ravi", "Kumar", "ravi@dynamiczippers.in"),
            ("priya.jw", "Priya", "Shankar", "priya@dynamiczippers.in"),
            ("karthik.jw", "Karthik", "Selvam", "karthik@dynamiczippers.in"),
        ]
        members = {}
        for uname, fn, ln, email in team_specs:
            u, created = User.objects.get_or_create(
                username=uname,
                defaults={"first_name": fn, "last_name": ln, "email": email, "is_active": True},
            )
            if created:
                u.set_password("User@12345")
                u.save(update_fields=["password"])
            UserCompany.objects.get_or_create(user=u, company=company)
            if jw_role:
                UserRole.objects.get_or_create(user=u, role=jw_role)
            members[uname] = u

        # ── 2. Internal & External Warehouses, Departments & UOMs ──────────
        def ensure_warehouse(code, name, wh_type, location):
            wh, created = Warehouse.objects.get_or_create(
                company=company,
                code=code,
                defaults={"name": name, "warehouse_type": wh_type, "location": location, "is_active": True},
            )
            updates = []
            if not created:
                if wh.warehouse_type != wh_type:
                    wh.warehouse_type = wh_type
                    updates.append("warehouse_type")
                if wh.name != name and not Warehouse.objects.filter(company=company, name=name).exclude(pk=wh.pk).exists():
                    wh.name = name
                    updates.append("name")
                if not wh.location and location:
                    wh.location = location
                    updates.append("location")
                if updates:
                    wh.save(update_fields=updates)
            return wh

        # Legacy stores — strictly separated (no overlap between Internal and External)
        wh_main = ensure_warehouse(
            "MAIN", "Main Factory Raw Store (Tiruppur)", Warehouse.TYPE_INTERNAL, "Unit 1 - Central Campus, Tiruppur"
        )
        wh_wip = ensure_warehouse(
            "WIP", "External Vendor WIP Hub", Warehouse.TYPE_EXTERNAL, "Vendor Transit Yard, Tiruppur"
        )
        wh_fg = ensure_warehouse(
            "FG", "In-House Finished Zippers Bay", Warehouse.TYPE_INTERNAL, "Unit 1 - Finished Goods Bay, Tiruppur"
        )

        # Dedicated Internal Warehouses (In-House Factory Only)
        wh_int_raw = ensure_warehouse(
            "INT-RAW", "In-House Raw & Tape Store (Unit 1)", Warehouse.TYPE_INTERNAL, "Unit 1 - Ground Floor, Tiruppur"
        )
        wh_int_wip = ensure_warehouse(
            "INT-WIP", "In-House Production Floor Store (Unit 1)", Warehouse.TYPE_INTERNAL, "Unit 1 - First Floor, Tiruppur"
        )
        wh_int_fg = ensure_warehouse(
            "INT-FG", "In-House Packing & Dispatch Store (Unit 1)", Warehouse.TYPE_INTERNAL, "Unit 1 - Dispatch Bay, Tiruppur"
        )

        # Dedicated External Warehouses (Outward Job Worker / Vendor Hubs Only)
        wh_ext_hub = ensure_warehouse(
            "EXT-HUB", "Outward Job Work Dispatch Hub (Gate B)", Warehouse.TYPE_EXTERNAL, "Outward Gate B, Tiruppur"
        )
        wh_ext_ret = ensure_warehouse(
            "EXT-RET", "Vendor Inward Receipt & QC Store (Dock B)", Warehouse.TYPE_EXTERNAL, "Inward QC Dock B, Tiruppur"
        )

        # Internal Factory Departments (scoped to Internal WIP / Raw warehouses)
        depts = {}
        for dcode, dname, dwh in [
            ("INT-WEAVE", "In-House Tape Weaving Floor", wh_int_wip),
            ("INT-DYE", "In-House Shade Dyeing Lab", wh_int_wip),
            ("INT-CUT", "In-House Cutting & Slider Assembly Floor", wh_int_wip),
            ("INT-PACK", "In-House Finishing & Export Packing", wh_int_fg),
        ]:
            dept, _ = Department.objects.get_or_create(
                company=company,
                warehouse=dwh,
                code=dcode,
                defaults={"name": dname, "is_active": True},
            )
            depts[dcode] = dept

        uoms = {}
        for code, name, wt in [
            ("PCS", "Pieces", False),
            ("ROLL", "Roll (200m)", False),
            ("KG", "Kilogram", True),
            ("MTR", "Meter", False),
            ("GRS", "Gross (144 pcs)", False),
        ]:
            u, _ = UnitOfMeasure.objects.get_or_create(
                company=company, code=code, defaults={"name": name, "is_weight_based": wt}
            )
            uoms[code] = u

        # ── 3. Product Categories & Zipper Products ────────────────────────
        cat_raw, _ = ProductCategory.objects.get_or_create(
            company=company, name="Zipper Raw Materials", parent=None, defaults={"prefix": "RAW"}
        )
        cat_comp, _ = ProductCategory.objects.get_or_create(
            company=company, name="Sliders & Metal Components", parent=None, defaults={"prefix": "CMP"}
        )
        cat_fin, _ = ProductCategory.objects.get_or_create(
            company=company, name="Finished Zippers", parent=None, defaults={"prefix": "ZIP"}
        )

        def make_product(code, name, cat, ptype, uom_code):
            p, _ = Product.objects.get_or_create(
                product_code=code,
                defaults={
                    "company": company,
                    "name": name,
                    "category": cat,
                    "product_type": ptype,
                    "base_uom": uoms[uom_code],
                },
            )
            return p

        raw_yarn = make_product("RAW-POLY-150D", "Polyester Yarn 150D/48F (Tape Warp)", cat_raw, "raw", "KG")
        raw_mono = make_product("RAW-NYL-MONO5", "Nylon #5 Monofilament Coil Wire", cat_raw, "raw", "KG")
        raw_tape5 = make_product("RAW-TAPE-5-GR", "#5 Greige Nylon Zipper Tape Roll", cat_raw, "raw", "ROLL")
        raw_tape3 = make_product("RAW-TAPE-3-IN", "#3 Invisible Concealed Tape Roll", cat_raw, "raw", "ROLL")
        raw_slider5 = make_product("RAW-SLD-5AL", "#5 Auto-Lock Metal Slider (Nickel)", cat_comp, "raw", "PCS")
        raw_slider3 = make_product("RAW-SLD-3INV", "#3 Invisible Concealed Slider", cat_comp, "raw", "PCS")
        raw_pinbox5 = make_product("RAW-PINBOX-5", "#5 Open-End Pin & Box Set", cat_comp, "raw", "PCS")
        raw_stop5 = make_product("RAW-STOP-5TB", "#5 Top & Bottom Stopper Set", cat_comp, "raw", "PCS")

        zip_nyl5_oe = make_product("ZIP-NYL5-OE-24", '#5 Nylon Coil Open-End Jacket Zipper 24" (Black)', cat_fin, "finished", "PCS")
        zip_nyl5_ce = make_product("ZIP-NYL5-CE-08", '#5 Nylon Coil Close-End Trouser Zipper 8" (Navy)', cat_fin, "finished", "PCS")
        zip_inv3_ce = make_product("ZIP-INV3-CE-18", '#3 Invisible Concealed Dress Zipper 18" (Maroon)', cat_fin, "finished", "PCS")
        zip_met5_oe = make_product("ZIP-MET5-OE-22", '#5 Brass Metal Open-End Denim Zipper 22" (Antique)', cat_fin, "finished", "PCS")
        zip_vis5_oe = make_product("ZIP-VIS5-OE-26", '#5 Vislon Molded Hoodie Zipper 26" (Olive)', cat_fin, "finished", "PCS")

        # Opening stock across General (MAIN), Internal (INT-RAW / INT-WIP / INT-FG), and External (EXT-HUB / EXT-RET) stores
        stock_rows = [
            # General Central Store (MAIN)
            (wh_main, raw_yarn, "KG", D("850")),
            (wh_main, raw_mono, "KG", D("420")),
            (wh_main, raw_tape5, "ROLL", D("320")),
            (wh_main, raw_tape3, "ROLL", D("180")),
            (wh_main, raw_slider5, "PCS", D("65000")),
            (wh_main, raw_slider3, "PCS", D("40000")),
            (wh_main, raw_pinbox5, "PCS", D("50000")),
            (wh_main, raw_stop5, "PCS", D("80000")),
            # Internal Raw & Tape Store (INT-RAW) — ready for Internal Job Work issues
            (wh_int_raw, raw_yarn, "KG", D("600")),
            (wh_int_raw, raw_mono, "KG", D("300")),
            (wh_int_raw, raw_tape5, "ROLL", D("260")),
            (wh_int_raw, raw_tape3, "ROLL", D("160")),
            (wh_int_raw, raw_slider5, "PCS", D("55000")),
            (wh_int_raw, raw_slider3, "PCS", D("35000")),
            (wh_int_raw, raw_pinbox5, "PCS", D("42000")),
            (wh_int_raw, raw_stop5, "PCS", D("60000")),
            # Internal WIP & FG stores
            (wh_int_wip, raw_tape5, "ROLL", D("95")),
            (wh_int_wip, raw_slider5, "PCS", D("18000")),
            (wh_int_fg, zip_nyl5_ce, "PCS", D("1200")),
            (wh_int_fg, zip_nyl5_oe, "PCS", D("900")),
            (wh_fg, zip_nyl5_ce, "PCS", D("1500")),
            (wh_fg, zip_nyl5_oe, "PCS", D("800")),
            # External Dispatch Hub (EXT-HUB) — ready for External Job Work issues
            (wh_ext_hub, raw_yarn, "KG", D("720")),
            (wh_ext_hub, raw_mono, "KG", D("350")),
            (wh_ext_hub, raw_tape5, "ROLL", D("290")),
            (wh_ext_hub, raw_tape3, "ROLL", D("175")),
            (wh_ext_hub, raw_slider5, "PCS", D("60000")),
            (wh_ext_hub, raw_slider3, "PCS", D("38000")),
            (wh_ext_hub, raw_pinbox5, "PCS", D("48000")),
            (wh_ext_hub, raw_stop5, "PCS", D("70000")),
            # External Receipt & QC Store (EXT-RET)
            (wh_ext_ret, zip_met5_oe, "PCS", D("600")),
            (wh_ext_ret, zip_vis5_oe, "PCS", D("750")),
        ]
        for wh, prod, ucode, qty in stock_rows:
            st, created = Stock.objects.get_or_create(
                company=company, product=prod, warehouse=wh, uom=uoms[ucode], defaults={"quantity": qty}
            )
            if not created and st.quantity < qty:
                st.quantity = qty
                st.save(update_fields=["quantity"])

        # ── 4. Item Roll Specs & Active BOMs ───────────────────────────────
        roll_specs = [
            (zip_nyl5_oe, D("7874"), D("1.50"), D("1.00"), D("5.00")),
            (zip_nyl5_ce, D("7874"), D("1.25"), D("1.00"), D("4.00")),
            (zip_inv3_ce, D("7874"), D("1.00"), D("0.75"), D("5.00")),
            (zip_met5_oe, D("3937"), D("1.50"), D("1.25"), D("6.00")),
            (zip_vis5_oe, D("3937"), D("1.75"), D("1.25"), D("5.00")),
        ]
        for prod, ipr, oe, ce, extra in roll_specs:
            ItemRollSpec.objects.get_or_create(
                company=company,
                product=prod,
                defaults={
                    "inches_per_roll": ipr,
                    "open_end_margin_inches": oe,
                    "close_end_margin_inches": ce,
                    "extra_percent": extra,
                    "remarks": "Standard 200m / 100m zipper roll calculation spec",
                    "created_by": admin_user,
                },
            )

        # Practical Zipper BOMs: (raw_material, uom, input_qty, output_pieces, wastage_percent, remarks)
        # e.g. 200m roll (7874") ÷ (24" cut + 1.5" open-end margin) = 308 pcs/roll + 5% cutting waste -> 293 net pcs/roll
        bom_specs = [
            (
                "BOM-NYL5-OE24",
                zip_nyl5_oe,
                "200m roll (7874\") · 24\" Open-End + 1.5\" margin",
                [
                    (raw_tape5, "ROLL", D("1"), D("308"), D("5.00"), '200m roll ÷ 25.5" = 308 pcs (+5% waste)'),
                    (raw_slider5, "PCS", D("1"), D("1"), D("1.00"), "1 auto-lock slider per zipper (+1% buffer)"),
                    (raw_pinbox5, "PCS", D("1"), D("1"), D("1.00"), "1 open-end pin & box set per zipper"),
                ],
            ),
            (
                "BOM-NYL5-CE08",
                zip_nyl5_ce,
                "200m roll (7874\") · 8\" Close-End + 1.0\" margin",
                [
                    (raw_tape5, "ROLL", D("1"), D("874"), D("4.00"), '200m roll ÷ 9.0" = 874 pcs (+4% waste)'),
                    (raw_slider5, "PCS", D("1"), D("1"), D("1.00"), "1 slider per trouser zipper"),
                    (raw_stop5, "PCS", D("1"), D("1"), D("1.00"), "1 top & bottom stopper set per zipper"),
                ],
            ),
            (
                "BOM-INV3-CE18",
                zip_inv3_ce,
                "200m roll (7874\") · 18\" Invisible + 0.75\" margin",
                [
                    (raw_tape3, "ROLL", D("1"), D("419"), D("5.00"), '200m roll ÷ 18.75" = 419 pcs (+5% waste)'),
                    (raw_slider3, "PCS", D("1"), D("1"), D("1.00"), "1 concealed slider per zipper"),
                    (raw_stop5, "PCS", D("1"), D("1"), D("1.00"), "1 bottom stopper per zipper"),
                ],
            ),
            (
                "BOM-MET5-OE22",
                zip_met5_oe,
                "100m roll (3937\") · 22\" Brass Open-End + 1.5\" margin",
                [
                    (raw_tape5, "ROLL", D("1"), D("167"), D("6.00"), '100m roll ÷ 23.5" = 167 pcs (+6% waste)'),
                    (raw_slider5, "PCS", D("1"), D("1"), D("1.00"), "1 brass slider per denim zipper"),
                    (raw_pinbox5, "PCS", D("1"), D("1"), D("1.00"), "1 brass pin & box per denim zipper"),
                ],
            ),
            (
                "BOM-VIS5-OE26",
                zip_vis5_oe,
                "100m roll (3937\") · 26\" Vislon Open-End + 1.75\" margin",
                [
                    (raw_tape5, "ROLL", D("1"), D("141"), D("5.00"), '100m roll ÷ 27.75" = 141 pcs (+5% waste)'),
                    (raw_slider5, "PCS", D("1"), D("1"), D("1.00"), "1 vislon slider per hoodie zipper"),
                    (raw_pinbox5, "PCS", D("1"), D("1"), D("1.00"), "1 open-end pin & box per hoodie zipper"),
                ],
            ),
        ]
        for bcode, item, bom_remark, items in bom_specs:
            bom, _ = BOM.objects.get_or_create(
                company=company,
                bom_code=bcode,
                defaults={"item": item, "is_active": True, "remarks": bom_remark},
            )
            if not bom.remarks and bom_remark:
                bom.remarks = bom_remark
                bom.save(update_fields=["remarks"])
            for rm, ucode, inp_q, out_p, waste_p, line_rem in items:
                per_pc = BOMItem.compute_per_piece(inp_q, out_p, waste_p)
                existing_line = BOMItem.objects.filter(
                    bom=bom, raw_material=rm, is_deleted=False
                ).first()
                if existing_line:
                    existing_line.uom = ucode
                    existing_line.input_qty = inp_q
                    existing_line.output_pieces = out_p
                    existing_line.wastage_percent = waste_p
                    existing_line.weight_grams = per_pc
                    if not existing_line.remarks:
                        existing_line.remarks = line_rem
                    existing_line.save(
                        update_fields=[
                            "uom", "input_qty", "output_pieces",
                            "wastage_percent", "weight_grams", "remarks",
                        ]
                    )
                else:
                    BOMItem.objects.create(
                        company=company,
                        bom=bom,
                        raw_material=rm,
                        uom=ucode,
                        input_qty=inp_q,
                        output_pieces=out_p,
                        wastage_percent=waste_p,
                        weight_grams=per_pc,
                        remarks=line_rem,
                    )

        # ── 5. Customers & Suppliers ───────────────────────────────────────
        customers = {}
        for code, name, gst, phone in [
            ("CUST-KPR", "KPR Garments Exports Pvt. Ltd.", "33AAACK1234F1Z5", "9842201100"),
            ("CUST-EST", "Eastman Apparels Tiruppur", "33AABCE5678G1Z2", "9842202200"),
            ("CUST-SHH", "Shahi Denim & Outerwear Works", "29AADCS9012H1Z8", "9845003300"),
            ("CUST-LOY", "Loyal Textile Fashion House", "33AAACL3456K1Z1", "9842204400"),
        ]:
            c, _ = Customer.objects.get_or_create(
                customer_code=code,
                defaults={
                    "company": company,
                    "name": name,
                    "tax_number": gst,
                    "is_tax_registered": True,
                    "phone": phone,
                    "status": "active",
                },
            )
            customers[code] = c

        suppliers = {}
        for code, name, phone in [
            ("SUP-MUR", "Sri Murugan Tape Weaving Works", "9842290001"),
            ("SUP-ANN", "Annai Dyeing & Finishing Mill", "9842290002"),
            ("SUP-KOV", "Kovai Precision Zip Assembly Unit", "9842290003"),
        ]:
            s, _ = Supplier.objects.get_or_create(
                supplier_code=code,
                defaults={"company": company, "name": name, "phone": phone},
            )
            suppliers[code] = s

        # ── 6. Job Work Masters (Types, Workers, Rates) ────────────────────
        cat_weave = JobWorkCategory.objects.get(company=company, code="WEAVING")
        cat_dye = JobWorkCategory.objects.get(company=company, code="DYEING")
        cat_paint = JobWorkCategory.objects.get(company=company, code="PAINT_PRINT")
        cat_cut = JobWorkCategory.objects.get(company=company, code="CUT_ASSEMBLY")

        def make_jtype(cat, code, name, ucode, rate):
            jt, _ = JobWorkType.objects.get_or_create(
                company=company,
                code=code,
                defaults={
                    "category": cat,
                    "name": name,
                    "uom": uoms[ucode],
                    "default_rate": rate,
                    "created_by": admin_user,
                },
            )
            return jt

        jt_weave5 = make_jtype(cat_weave, "WEAVE-5", "#5 Nylon Tape Weaving & Coiling", "PCS", D("0.85"))
        jt_weave3 = make_jtype(cat_weave, "WEAVE-3", "#3 Invisible Tape Weaving", "PCS", D("0.65"))
        jt_dye_vat = make_jtype(cat_dye, "DYE-VAT", "High-Temp Shade Vat Dyeing", "PCS", D("0.55"))
        jt_dye_inv = make_jtype(cat_dye, "DYE-INV", "Concealed Tape Shade Matching", "PCS", D("0.50"))
        jt_paint = make_jtype(cat_paint, "PNT-ENM", "Slider Powder-Coat Enamel Painting", "PCS", D("0.45"))
        jt_print = make_jtype(cat_paint, "PRT-LOG", "Puller Custom Brand Logo Printing", "PCS", D("0.60"))
        jt_cut_oe = make_jtype(cat_cut, "CUT-OE", "Open-End Cutting, Pin-Box & Slider Assembly", "PCS", D("1.40"))
        jt_cut_ce = make_jtype(cat_cut, "CUT-CE", "Close-End Cutting & Ultrasonic Bottom Stop", "PCS", D("1.10"))

        def make_worker(code, name, contact, phone, city, gst, cats):
            w, created = JobWorker.objects.get_or_create(
                company=company,
                worker_code=code,
                defaults={
                    "name": name,
                    "contact_person": contact,
                    "phone": phone,
                    "address": f"SIDCO Industrial Estate, {city}",
                    "city": city,
                    "state": "Tamil Nadu",
                    "pincode": "641602",
                    "gst_number": gst,
                    "bank_name": "Karur Vysya Bank",
                    "bank_account_number": f"16021550000{code[-3:]}",
                    "bank_ifsc": "KVBL0001602",
                    "created_by": admin_user,
                },
            )
            if created:
                w.categories.set(cats)
            return w

        w_murugan = make_worker("JW-001", "Sri Murugan Tape Weaving Works", "Muruganandam", "9842211101", "Tiruppur", "33AAAFM1111A1Z5", [cat_weave])
        w_annai = make_worker("JW-002", "Annai Dyeing & Finishing House", "Senthil Kumar", "9842211102", "Perundurai", "33AABFA2222B1Z3", [cat_dye])
        w_balaji = make_worker("JW-003", "Balaji Slider Enamel & Print", "Balasubramanian", "9842211103", "Coimbatore", "33AACFB3333C1Z1", [cat_paint])
        w_kovai = make_worker("JW-004", "Kovai Precision Zip Assembly", "Aravind Raj", "9842211104", "Coimbatore", "33AADFK4444D1Z9", [cat_cut])
        w_velan = make_worker("JW-005", "Velan Fasteners & Cutting Unit", "Velusamy", "9842211105", "Tiruppur", "33AAEFV5555E1Z7", [cat_weave, cat_cut])

        for w, jt, r in [
            (w_murugan, jt_weave5, D("0.80")),
            (w_annai, jt_dye_vat, D("0.52")),
            (w_balaji, jt_paint, D("0.42")),
            (w_kovai, jt_cut_oe, D("1.35")),
            (w_kovai, jt_cut_ce, D("1.05")),
            (w_velan, jt_weave3, D("0.62")),
        ]:
            JobWorkerRate.objects.get_or_create(
                company=company,
                worker=w,
                job_type=jt,
                effective_date=today - timedelta(days=30),
                defaults={"rate": r, "created_by": admin_user},
            )

        # ── 7. Helper to create Sales Order + Line ─────────────────────────
        def make_so(cust_key, po_ref, prod, qty, rate, delivery_offset_days):
            so = SalesOrder.objects.create(
                company=company,
                customer=customers[cust_key],
                status="approved",
                customer_po_ref=po_ref,
                delivery_date=today + timedelta(days=delivery_offset_days),
                created_by=admin_user,
            )
            line = SalesOrderItem.objects.create(
                sales_order=so,
                item=prod,
                quantity=qty,
                uom=uoms["PCS"],
                rate=rate,
            )
            return so, line

        def stages_payload(qty, start_d, due_d, skip_paint=False):
            out = []
            for idx, cat in enumerate([cat_weave, cat_dye, cat_paint, cat_cut]):
                skip = skip_paint and cat == cat_paint
                out.append({
                    "category": cat.id,
                    "planned_qty": None if skip else qty,
                    "uom": uoms["PCS"].id,
                    "start_date": None if skip else start_d + timedelta(days=idx),
                    "due_date": None if skip else due_d,
                    "skip": skip,
                    "skip_reason_type": "not_required" if skip else "",
                    "skip_reason": "Standard self-color slider" if skip else "",
                })
            return out

        def seed_internal_orders_and_backfill():
            # Backfill existing orders that do not have a warehouse assigned yet
            JobWorkOrder.objects.filter(
                company=company, warehouse__isnull=True, job_work_mode=JobWorkOrder.MODE_EXTERNAL
            ).update(warehouse=wh_ext_hub)
            JobWorkOrder.objects.filter(
                company=company, warehouse__isnull=True, job_work_mode=JobWorkOrder.MODE_INTERNAL
            ).update(warehouse=wh_int_raw)

            if JobWorkOrder.objects.filter(company=company, remarks__contains="[DEMO-ZIPPER-INTERNAL]").exists():
                return

            # Internal Order A: In-House Floor Cutting & Assembly (INT-RAW + INT-CUT)
            _, line_int1 = make_so("CUST-KPR", "KPR-INT-2026-301", zip_nyl5_ce, D("3000"), D("12.00"), 6)
            o_int1 = jw_order_svc.create_job_order(
                company, admin_user,
                sales_order_item_id=line_int1.id,
                qty_from_stock=D("0"),
                qty_for_job_work=D("3000"),
                delivery_mode="full",
                job_work_mode=JobWorkOrder.MODE_INTERNAL,
                warehouse_id=wh_int_raw.id,
                department_id=depts["INT-CUT"].id,
                order_date=today - timedelta(days=3),
                due_date=today + timedelta(days=6),
                assigned_member_ids=[members["ravi.jw"].id, members["priya.jw"].id],
                remarks="[DEMO-ZIPPER-INTERNAL] In-House Trouser Zippers — Internal Floor Production",
                stages=stages_payload(D("3000"), today - timedelta(days=3), today + timedelta(days=6), skip_paint=True),
            )
            si1_map = {s.category.code: s for s in o_int1.stages.select_related("category")}
            ai1_w = jw_ops.assign(
                si1_map["WEAVING"], w_murugan, jt_weave5, D("3000"), D("0.75"),
                admin_user, due_date=today, assigned_date=today - timedelta(days=3),
                notes="In-house loom shift #1",
            )
            jw_ops.issue(
                company, ai1_w, wh_int_raw,
                [{"product": raw_tape5, "uom": uoms["ROLL"], "qty": D("10"), "rolls_issued": D("10"), "deduction_rate": D("420")}],
                admin_user, today - timedelta(days=2),
            )
            jw_ops.receive(
                company, ai1_w, wh_int_wip, zip_nyl5_ce, uoms["PCS"],
                D("3000"), D("25"), D("5"), D("10"), D("0"), admin_user, today - timedelta(days=1),
                "Internal weaving shift completed",
            )
            jw_order_svc.confirm_stage(si1_map["WEAVING"].id, admin_user, D("3000"), "Moved to In-House Dyeing")

            # Internal Order B: Ready to Switch / Split to External (INT-WIP + INT-WEAVE)
            _, line_int2 = make_so("CUST-LOY", "LOY-INT-2026-302", zip_inv3_ce, D("4000"), D("14.50"), 9)
            jw_order_svc.create_job_order(
                company, admin_user,
                sales_order_item_id=line_int2.id,
                qty_from_stock=D("0"),
                qty_for_job_work=D("4000"),
                delivery_mode="full",
                job_work_mode=JobWorkOrder.MODE_INTERNAL,
                warehouse_id=wh_int_raw.id,
                department_id=depts["INT-WEAVE"].id,
                order_date=today,
                due_date=today + timedelta(days=9),
                assigned_member_ids=[members["karthik.jw"].id],
                remarks="[DEMO-ZIPPER-INTERNAL] In-House Invisible Zippers — Ready for Internal/External Split",
                stages=stages_payload(D("4000"), today, today + timedelta(days=9), skip_paint=True),
            )

        # Idempotency guard: if external demo orders already exist, still ensure warehouses & internal demo orders exist
        if JobWorkOrder.objects.filter(company=company, remarks__contains="[DEMO-ZIPPER]").exists():
            seed_internal_orders_and_backfill()
            self.stdout.write(
                self.style.SUCCESS(
                    "Internal & External Warehouses (INT-RAW, INT-WIP, INT-FG, EXT-HUB, EXT-RET), "
                    "Internal Departments, stock, and Internal Job Work demo orders synced cleanly!"
                )
            )
            return

        # ── ORDER 1: COMPLETED (12 days ago) — Full 4-stage lifecycle + Paid Bill ──
        _, line1 = make_so("CUST-KPR", "KPR-PO-2026-101", zip_nyl5_oe, D("5000"), D("18.50"), -1)
        o1 = jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line1.id,
            qty_from_stock=D("0"),
            qty_for_job_work=D("5000"),
            delivery_mode="full",
            order_date=today - timedelta(days=12),
            due_date=today - timedelta(days=1),
            assigned_member_ids=[members["ravi.jw"].id, members["priya.jw"].id],
            remarks="[DEMO-ZIPPER] Export Jacket Order — Full 4-Stage Completed",
            stages=stages_payload(D("5000"), today - timedelta(days=12), today - timedelta(days=1)),
        )
        s1_map = {s.category.code: s for s in o1.stages.select_related("category")}
        # Stage 1: Weaving
        a1_w = jw_ops.assign(s1_map["WEAVING"], w_murugan, jt_weave5, D("5000"), D("0.80"), admin_user, due_date=today - timedelta(days=9), assigned_date=today - timedelta(days=12))
        jw_ops.issue(company, a1_w, wh_main, [{"product": raw_yarn, "uom": uoms["KG"], "qty": D("35"), "rolls_issued": D("18"), "deduction_rate": D("120")}], admin_user, today - timedelta(days=12), transport_name="KPN Cargo", lr_number="LR-1001", vehicle_number="TN-39-AB-1102")
        r1_w = jw_ops.receive(company, a1_w, wh_wip, zip_nyl5_oe, uoms["PCS"], D("5000"), D("80"), D("20"), D("18"), D("0"), admin_user, today - timedelta(days=10), "Weaving tension OK")
        jw_order_svc.confirm_stage(s1_map["WEAVING"].id, admin_user, D("5000"), "Approved for Dyeing")
        # Stage 2: Dyeing
        a1_d = jw_ops.assign(s1_map["DYEING"], w_annai, jt_dye_vat, D("5000"), D("0.52"), admin_user, due_date=today - timedelta(days=7), assigned_date=today - timedelta(days=9))
        r1_d = jw_ops.receive(company, a1_d, wh_wip, zip_nyl5_oe, uoms["PCS"], D("5000"), D("90"), D("40"), D("0"), D("0"), admin_user, today - timedelta(days=8), "Jet Black shade matched")
        jw_order_svc.confirm_stage(s1_map["DYEING"].id, admin_user, D("5000"), "Shade lab pass")
        # Stage 3: Painting
        a1_p = jw_ops.assign(s1_map["PAINT_PRINT"], w_balaji, jt_paint, D("5000"), D("0.42"), admin_user, due_date=today - timedelta(days=5), assigned_date=today - timedelta(days=7))
        r1_p = jw_ops.receive(company, a1_p, wh_wip, zip_nyl5_oe, uoms["PCS"], D("5000"), D("45"), D("20"), D("0"), D("0"), admin_user, today - timedelta(days=6), "Matte black enamel cured")
        jw_order_svc.confirm_stage(s1_map["PAINT_PRINT"].id, admin_user, D("5000"), "Pass")
        # Stage 4: Cutting & Assembly + Job Sheet
        jw_ops.generate_job_sheet(s1_map["CUT_ASSEMBLY"], D("24"), admin_user, zip_end_type=JobWorkJobSheet.ZIP_END_OPEN, sheet_date=today - timedelta(days=5))
        a1_c = jw_ops.assign(s1_map["CUT_ASSEMBLY"], w_kovai, jt_cut_oe, D("5000"), D("1.35"), admin_user, due_date=today - timedelta(days=2), assigned_date=today - timedelta(days=5))
        jw_ops.issue(company, a1_c, wh_main, [{"product": raw_tape5, "uom": uoms["ROLL"], "qty": D("18"), "rolls_issued": D("18"), "deduction_rate": D("450")}, {"product": raw_slider5, "uom": uoms["PCS"], "qty": D("5000"), "pullers_issued": D("5000"), "deduction_rate": D("3.50")}], admin_user, today - timedelta(days=5), transport_name="SRS Parcel", lr_number="LR-1044", vehicle_number="TN-37-CD-4409")
        r1_c = jw_ops.receive(company, a1_c, wh_fg, zip_nyl5_oe, uoms["PCS"], D("5000"), D("35"), D("15"), D("18"), D("5000"), admin_user, today - timedelta(days=3), "Final 100% pull-test passed")
        jw_order_svc.confirm_stage(s1_map["CUT_ASSEMBLY"].id, admin_user, D("5000"), "Ready for export packing")
        # Bill & Pay Sri Murugan + Kovai
        b1 = jw_ops.make_bill(company, w_murugan, [r1_w.id], admin_user, today - timedelta(days=6), "Weaving settlement", gst_percent=D("5"), tds_percent=D("1"))
        jw_ops.approve_bill(company, b1.id, admin_user)
        jw_ops.pay_bill(company, b1.id, admin_user, payment_mode="NEFT", payment_reference="UTR20261219001")

        b2 = jw_ops.make_bill(company, w_kovai, [r1_c.id], admin_user, today - timedelta(days=2), "Assembly bill #1", gst_percent=D("5"), tds_percent=D("2"))
        jw_ops.approve_bill(company, b2.id, admin_user)
        jw_ops.pay_bill(company, b2.id, admin_user, payment_mode="RTGS", payment_reference="UTR20261223009")

        # ── ORDER 2: IN PROGRESS (9 days ago) — Partial Stock + Cutting WIP + Shortage + Approved Bill ──
        _, line2 = make_so("CUST-EST", "EST-PO-8842", zip_nyl5_ce, D("8000"), D("11.25"), 3)
        o2 = jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line2.id,
            qty_from_stock=D("1500"),
            qty_for_job_work=D("6500"),
            delivery_mode="partial",
            order_date=today - timedelta(days=9),
            due_date=today + timedelta(days=3),
            assigned_member_ids=[members["priya.jw"].id],
            remarks="[DEMO-ZIPPER] Trouser Zip Batch — 1500 from FG stock, 6500 Job Work",
            stages=stages_payload(D("6500"), today - timedelta(days=9), today + timedelta(days=3), skip_paint=True),
        )
        s2_map = {s.category.code: s for s in o2.stages.select_related("category")}
        a2_w = jw_ops.assign(s2_map["WEAVING"], w_murugan, jt_weave5, D("6500"), D("0.80"), admin_user, due_date=today - timedelta(days=5), assigned_date=today - timedelta(days=9))
        jw_ops.issue(company, a2_w, wh_main, [{"product": raw_tape5, "uom": uoms["ROLL"], "qty": D("12"), "rolls_issued": D("12"), "deduction_rate": D("450")}], admin_user, today - timedelta(days=9))
        r2_w = jw_ops.receive(company, a2_w, wh_wip, zip_nyl5_ce, uoms["PCS"], D("6500"), D("85"), D("25"), D("10"), D("0"), admin_user, today - timedelta(days=6), "2 rolls short returned")
        jw_order_svc.confirm_stage(s2_map["WEAVING"].id, admin_user, D("6500"))
        # Approved bill waiting for payment (includes shortage deduction!)
        b3 = jw_ops.make_bill(company, w_murugan, [r2_w.id], admin_user, today - timedelta(days=4), "Batch #2 weaving", gst_percent=D("5"), tds_percent=D("1"))
        jw_ops.approve_bill(company, b3.id, admin_user)

        a2_d = jw_ops.assign(s2_map["DYEING"], w_annai, jt_dye_vat, D("6500"), D("0.52"), admin_user, due_date=today - timedelta(days=2), assigned_date=today - timedelta(days=5))
        r2_d = jw_ops.receive(company, a2_d, wh_wip, zip_nyl5_ce, uoms["PCS"], D("6500"), D("110"), D("40"), D("0"), D("0"), admin_user, today - timedelta(days=3), "Navy Blue shade OK")
        jw_order_svc.confirm_stage(s2_map["DYEING"].id, admin_user, D("6500"))

        jw_ops.generate_job_sheet(s2_map["CUT_ASSEMBLY"], D("8"), admin_user, zip_end_type=JobWorkJobSheet.ZIP_END_CLOSE, sheet_date=today - timedelta(days=2))
        a2_c = jw_ops.assign(s2_map["CUT_ASSEMBLY"], w_kovai, jt_cut_ce, D("6500"), D("1.05"), admin_user, due_date=today + timedelta(days=2), assigned_date=today - timedelta(days=2))
        jw_ops.issue(company, a2_c, wh_main, [{"product": raw_tape5, "uom": uoms["ROLL"], "qty": D("10"), "rolls_issued": D("10"), "deduction_rate": D("450")}, {"product": raw_slider5, "uom": uoms["PCS"], "qty": D("6500"), "pullers_issued": D("6500"), "deduction_rate": D("3.00")}], admin_user, today - timedelta(days=2))
        jw_ops.receive(company, a2_c, wh_fg, zip_nyl5_ce, uoms["PCS"], D("3500"), D("45"), D("15"), D("5"), D("3560"), admin_user, today - timedelta(days=1), "Partial lot #1 received")

        # ── ORDER 3: IN PROGRESS + OVERDUE (6 days ago) ────────────────────
        _, line3 = make_so("CUST-LOY", "LOY-DRS-419", zip_inv3_ce, D("4000"), D("14.00"), -1)
        o3 = jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line3.id,
            qty_from_stock=D("0"),
            qty_for_job_work=D("4000"),
            delivery_mode="full",
            order_date=today - timedelta(days=6),
            due_date=today - timedelta(days=1),
            assigned_member_ids=[members["ravi.jw"].id],
            remarks="[DEMO-ZIPPER] Urgent Maroon Invisible Dress Zippers — Overdue",
            stages=stages_payload(D("4000"), today - timedelta(days=6), today - timedelta(days=1), skip_paint=True),
        )
        s3_map = {s.category.code: s for s in o3.stages.select_related("category")}
        a3_w = jw_ops.assign(s3_map["WEAVING"], w_velan, jt_weave3, D("4000"), D("0.62"), admin_user, due_date=today - timedelta(days=4), assigned_date=today - timedelta(days=6))
        r3_w = jw_ops.receive(company, a3_w, wh_wip, zip_inv3_ce, uoms["PCS"], D("4000"), D("95"), D("35"), D("0"), D("0"), admin_user, today - timedelta(days=4))
        jw_order_svc.confirm_stage(s3_map["WEAVING"].id, admin_user, D("4000"))
        # Overdue dyeing assignment!
        a3_d = jw_ops.assign(s3_map["DYEING"], w_annai, jt_dye_inv, D("4000"), D("0.50"), admin_user, due_date=today - timedelta(days=2), assigned_date=today - timedelta(days=4), notes="Urgent maroon lab-dip follow-up")
        jw_ops.issue(company, a3_d, wh_main, [{"product": raw_tape3, "uom": uoms["ROLL"], "qty": D("12"), "rolls_issued": D("12"), "deduction_rate": D("380")}], admin_user, today - timedelta(days=4), expected_return_date=today - timedelta(days=2), transport_name="Local Tempo", vehicle_number="TN-39-XY-7712")

        # ── ORDER 4: IN PROGRESS (4 days ago) + Linked Delivery DC + Draft Bill ──
        _, line4 = make_so("CUST-SHH", "SHAHI-DNM-772", zip_met5_oe, D("3500"), D("28.00"), 5)
        o4 = jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line4.id,
            qty_from_stock=D("0"),
            qty_for_job_work=D("3500"),
            delivery_mode="full",
            order_date=today - timedelta(days=4),
            due_date=today + timedelta(days=5),
            assigned_member_ids=[members["karthik.jw"].id],
            remarks="[DEMO-ZIPPER] Antique Brass Denim Jacket Zippers",
            stages=stages_payload(D("3500"), today - timedelta(days=4), today + timedelta(days=5)),
        )
        s4_map = {s.category.code: s for s in o4.stages.select_related("category")}
        a4_w = jw_ops.assign(s4_map["WEAVING"], w_murugan, jt_weave5, D("3500"), D("0.80"), admin_user, due_date=today - timedelta(days=2), assigned_date=today - timedelta(days=4))
        r4_w = jw_ops.receive(company, a4_w, wh_wip, zip_met5_oe, uoms["PCS"], D("3500"), D("65"), D("15"), D("0"), D("0"), admin_user, today - timedelta(days=2))
        jw_order_svc.confirm_stage(s4_map["WEAVING"].id, admin_user, D("3500"))
        # Draft bill ready for approval
        jw_ops.make_bill(company, w_annai, [r1_d.id, r2_d.id], admin_user, today - timedelta(days=1), "Monthly dyeing batch (Draft)", gst_percent=D("5"), tds_percent=D("1"))
        # Linked Delivery JobWorkChallan
        a4_d = jw_ops.assign(s4_map["DYEING"], w_annai, jt_dye_vat, D("3500"), D("0.52"), admin_user, due_date=today + timedelta(days=2), assigned_date=today - timedelta(days=2))
        dc = JobWorkChallan.objects.create(
            company=company,
            dc_date=today - timedelta(days=2),
            warehouse=wh_main,
            supplier=suppliers["SUP-ANN"],
            job_work_order=o4,
            job_work_assignment=a4_d,
            status="sent",
            transport_name="Tiruppur Express",
            lr_number="JWC-LR-502",
            driver_name="Mani",
            remarks="Antique denim tape sent for indigo shade dyeing",
            created_by=admin_user,
        )
        JobWorkItem.objects.create(challan=dc, product=raw_tape5, uom=uoms["ROLL"], quantity_sent=D("22"), remarks="22 rolls #5 tape")
        jw_ops.issue(company, a4_d, wh_main, [{"product": raw_tape5, "uom": uoms["ROLL"], "qty": D("22"), "rolls_issued": D("22"), "deduction_rate": D("450")}], admin_user, today - timedelta(days=2), transport_name="Tiruppur Express", lr_number="JWC-LR-502", delivery_challan=dc)

        # ── ORDER 5: IN PROGRESS (2 days ago, activity TODAY!) ─────────────
        _, line5 = make_so("CUST-KPR", "KPR-HDY-2026-205", zip_vis5_oe, D("6000"), D("22.50"), 7)
        o5 = jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line5.id,
            qty_from_stock=D("0"),
            qty_for_job_work=D("6000"),
            delivery_mode="full",
            order_date=today - timedelta(days=2),
            due_date=today + timedelta(days=7),
            assigned_member_ids=[members["ravi.jw"].id, members["karthik.jw"].id],
            remarks="[DEMO-ZIPPER] Olive Vislon Hoodie Zippers — Today Activity",
            stages=stages_payload(D("6000"), today - timedelta(days=2), today + timedelta(days=7)),
        )
        s5_map = {s.category.code: s for s in o5.stages.select_related("category")}
        a5_w = jw_ops.assign(s5_map["WEAVING"], w_velan, jt_weave5, D("6000"), D("0.85"), admin_user, due_date=today + timedelta(days=2), assigned_date=today - timedelta(days=2))
        jw_ops.issue(company, a5_w, wh_main, [{"product": raw_yarn, "uom": uoms["KG"], "qty": D("48"), "rolls_issued": D("24"), "deduction_rate": D("150")}], admin_user, today - timedelta(days=1))
        jw_ops.receive(company, a5_w, wh_wip, zip_vis5_oe, uoms["PCS"], D("3000"), D("20"), D("5"), D("12"), D("0"), admin_user, today, "Lot #1 received today")

        # ── ORDER 6: PENDING / READY (TODAY) ───────────────────────────────
        _, line6 = make_so("CUST-EST", "EST-JKT-9011", zip_nyl5_oe, D("2500"), D("19.00"), 10)
        jw_order_svc.create_job_order(
            company, admin_user,
            sales_order_item_id=line6.id,
            qty_from_stock=D("500"),
            qty_for_job_work=D("2000"),
            delivery_mode="partial",
            order_date=today,
            due_date=today + timedelta(days=10),
            assigned_member_ids=[members["priya.jw"].id],
            remarks="[DEMO-ZIPPER] New Jacket Zipper Order Created Today — Ready to Assign",
            stages=stages_payload(D("2000"), today, today + timedelta(days=10)),
        )

        # ── INTERNAL JOB WORK DEMO ORDERS + WAREHOUSE BACKFILL ──────────────
        seed_internal_orders_and_backfill()

        # ── EXTRA APPROVED SALES ORDER (ready for user to test "New Job Work Order" screen!) ──
        make_so("CUST-SHH", "SHAHI-NEW-2026-999", zip_met5_oe, D("4500"), D("27.50"), 14)

        self.stdout.write(
            self.style.SUCCESS(
                "Zipper industry demo data seeded!\n"
                f"  Company: {company.name}\n"
                "  Users: admin (Admin@12345), ravi.jw / priya.jw / karthik.jw (User@12345)\n"
                "  Warehouses: Internal (INT-RAW, INT-WIP, INT-FG, FG) · External (EXT-HUB, EXT-RET, WIP) · General (MAIN)\n"
                "  Orders: 6 External + 2 Internal Job Work Orders + 1 Unplanned Sales Order\n"
                "  Includes: 5 Workers, 8 Work Types, 4 Internal Departments, 12 Zipper Products, 5 BOMs, 5 Roll Specs, Issue/Receipt DCs, Cutting Sheets, Shortages & Bills."
            )
        )
