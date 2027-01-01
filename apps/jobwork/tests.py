"""
Run with:   python manage.py test apps.jobwork
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APITestCase

from apps.companies.models import Company
from apps.customers.models import Customer
from apps.inventory.models import Stock, StockReservation, Warehouse
from apps.product.models import Product, ProductCategory, UnitOfMeasure
from apps.sales.models import SalesOrder, SalesOrderItem
from apps.users.models import Permission, Role, UserRole

from .models import JobWorkCategory, JobWorkOrder, JobWorkStage

User = get_user_model()
D = Decimal


class Base(APITestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Dynamic", is_default=True)
        self.admin = User.objects.create_user("admin", password="x", is_superuser=True)
        self.admin.companies.add(self.company)
        call_command("seed_jobwork_masters", verbosity=0)

        self.uom = UnitOfMeasure.objects.create(company=self.company, name="Pieces", code="PCS")
        self.roll_uom = UnitOfMeasure.objects.create(company=self.company, name="Roll", code="ROLL")
        cat = ProductCategory.objects.create(company=self.company, name="Zips")
        self.product = Product.objects.create(
            company=self.company, product_code="ZIP-1", name="Cut Zip 5\"",
            category=cat, product_type="finished", base_uom=self.uom,
        )
        self.wh1 = Warehouse.objects.create(company=self.company, name="Main", code="MAIN")
        self.wh2 = Warehouse.objects.create(company=self.company, name="Second", code="SEC")

        self.customer = Customer.objects.create(
            company=self.company, customer_code="C1", name="Acme", phone="9"
        )
        self.so, self.line = self.make_order(D("1000"))

        self.client.force_authenticate(self.admin)
        self.H = {"HTTP_X_COMPANY_ID": str(self.company.id)}

    # helpers --------------------------------------------------------
    def make_order(self, qty, status="approved"):
        so = SalesOrder.objects.create(
            company=self.company, customer=self.customer, status=status,
            customer_po_ref="PO-77",
        )
        line = SalesOrderItem.objects.create(
            sales_order=so, item=self.product, quantity=qty, uom=self.uom, rate=1
        )
        return so, line

    def stock(self, wh, qty):
        Stock.objects.update_or_create(
            company=self.company, product=self.product, warehouse=wh, uom=self.uom,
            defaults={"quantity": qty},
        )

    def post(self, url, data=None, **kw):
        return self.client.post(url, data or {}, format="json", **self.H, **kw)

    def create_order(self, from_stock="0", job="1000", **extra):
        body = {"sales_order_item": self.line.id, "qty_from_stock": from_stock,
                "qty_for_job_work": job, **extra}
        return self.post("/api/jobwork/orders/", body)

    def stage(self, order_data, code):
        return next(s for s in order_data["stages"] if s["category_code"] == code)

    def user_with(self, *codes):
        u = User.objects.create_user(f"u{User.objects.count()}", password="x")
        u.companies.add(self.company)
        role = Role.objects.create(name=f"r{Role.objects.count()}", company=self.company)
        for c in codes:
            role.permissions.add(Permission.objects.get(code=c))
        UserRole.objects.create(user=u, role=role)
        return u


class StockCheckTests(Base):
    def url(self, extra=""):
        return f"/api/jobwork/orders/stock-check/?sales_order={self.so.id}{extra}"

    def test_all_warehouses_and_filter(self):
        self.stock(self.wh1, D("300"))
        self.stock(self.wh2, D("200"))
        line = self.client.get(self.url(), **self.H).json()["lines"][0]
        self.assertEqual(D(line["on_hand_total"]), D("500"))
        self.assertEqual(D(line["available_qty"]), D("500"))
        self.assertEqual(len(line["warehouses"]), 2)
        self.assertEqual(line["stock_status"], "partial")
        self.assertEqual(D(line["suggested_from_stock"]), D("500"))
        self.assertEqual(D(line["suggested_job_work_qty"]), D("500"))

        only_main = self.client.get(self.url(f"&warehouses={self.wh1.id}"), **self.H).json()["lines"][0]
        self.assertEqual(D(only_main["available_qty"]), D("300"))
        self.assertEqual(D(only_main["on_hand_total"]), D("500"))

    def test_status_labels(self):
        line = self.client.get(self.url(), **self.H).json()["lines"][0]
        self.assertEqual(line["stock_status"], "needs_job_work")
        self.stock(self.wh1, D("1000"))
        line = self.client.get(self.url(), **self.H).json()["lines"][0]
        self.assertEqual(line["stock_status"], "in_stock")

    def test_reserved_quantity_is_taken_off(self):
        self.stock(self.wh1, D("1000"))
        other_so, other_line = self.make_order(D("10"))
        StockReservation.objects.create(
            company=self.company, sales_order=other_so, sales_order_item=other_line,
            product=self.product, uom=self.uom, reserved_qty=D("250"),
        )
        line = self.client.get(self.url(), **self.H).json()["lines"][0]
        self.assertEqual(D(line["available_qty"]), D("750"))
        self.assertEqual(D(line["reserved_qty"]), D("250"))

    def test_requires_sales_order(self):
        r = self.client.get("/api/jobwork/orders/stock-check/", **self.H)
        self.assertEqual(r.status_code, 400)


class CreateOrderTests(Base):
    def test_partial_split_and_stage_setup(self):
        r = self.create_order(from_stock="400", job="600", delivery_mode="partial")
        self.assertEqual(r.status_code, 201, r.json())
        d = r.json()
        self.assertTrue(d["order_number"].startswith("JWO-"))
        self.assertEqual([s["category_code"] for s in d["stages"]],
                         ["WEAVING", "DYEING", "PAINT_PRINT", "CUT_ASSEMBLY"])
        self.assertEqual([s["status"] for s in d["stages"]], ["ready", "locked", "locked", "locked"])
        self.assertEqual(D(d["qty_for_job_work"]), D("600"))
        self.assertEqual(d["customer_po_ref"], "PO-77")
        self.assertEqual(d["status"], "pending")

    def test_cannot_exceed_remaining_quantity(self):
        self.assertEqual(self.create_order(from_stock="400", job="700").status_code, 400)
        self.assertEqual(self.create_order(from_stock="400", job="600").status_code, 201)
        # line is fully covered now
        self.assertEqual(self.create_order(job="1").status_code, 400)

    def test_cancelled_order_gives_quantity_back(self):
        first = self.create_order(job="1000").json()
        self.assertEqual(self.post(f"/api/jobwork/orders/{first['id']}/cancel/").status_code, 200)
        self.assertEqual(self.create_order(job="1000").status_code, 201)

    def test_two_orders_split_one_line(self):
        self.assertEqual(self.create_order(job="400").status_code, 201)
        self.assertEqual(self.create_order(job="600").status_code, 201)

    def test_only_approved_sales_order(self):
        so, line = self.make_order(D("10"), status="draft")
        r = self.post("/api/jobwork/orders/", {"sales_order_item": line.id, "qty_for_job_work": "10"})
        self.assertEqual(r.status_code, 400)

    def test_job_quantity_must_be_positive(self):
        self.assertEqual(self.create_order(job="0").status_code, 400)

    def test_per_stage_quantity_and_unit(self):
        stages = [
            {"category": JobWorkCategory.objects.get(code="WEAVING").id, "planned_qty": "12", "uom": self.roll_uom.id},
            {"category": JobWorkCategory.objects.get(code="CUT_ASSEMBLY").id},
        ]
        d = self.create_order(job="1000", stages=stages).json()
        self.assertEqual(len(d["stages"]), 2)
        weaving = self.stage(d, "WEAVING")
        self.assertEqual((D(weaving["planned_qty"]), weaving["uom_code"]), (D("12"), "ROLL"))
        cutting = self.stage(d, "CUT_ASSEMBLY")
        self.assertEqual((D(cutting["planned_qty"]), cutting["uom_code"]), (D("1000"), "PCS"))

    def test_skip_stage_at_creation(self):
        ids = {c.code: c.id for c in JobWorkCategory.objects.all()}
        stages = [
            {"category": ids["WEAVING"], "skip": True, "skip_reason_type": "already_finished"},
            {"category": ids["DYEING"]},
            {"category": ids["CUT_ASSEMBLY"]},
        ]
        d = self.create_order(stages=stages).json()
        self.assertEqual(self.stage(d, "WEAVING")["status"], "skipped")
        self.assertEqual(self.stage(d, "DYEING")["status"], "ready")
        self.assertEqual(self.stage(d, "CUT_ASSEMBLY")["status"], "locked")

    def test_cannot_skip_everything_at_creation(self):
        ids = {c.code: c.id for c in JobWorkCategory.objects.all()}
        stages = [{"category": ids["WEAVING"], "skip": True, "skip_reason_type": "not_required"}]
        self.assertEqual(self.create_order(stages=stages).status_code, 400)

    def test_skip_reason_other_needs_text(self):
        ids = {c.code: c.id for c in JobWorkCategory.objects.all()}
        stages = [
            {"category": ids["WEAVING"], "skip": True, "skip_reason_type": "other"},
            {"category": ids["DYEING"]},
        ]
        self.assertEqual(self.create_order(stages=stages).status_code, 400)

    def test_company_isolation(self):
        d = self.create_order().json()
        other = Company.objects.create(name="Other")
        self.admin.companies.add(other)
        r = self.client.get(f"/api/jobwork/orders/{d['id']}/", HTTP_X_COMPANY_ID=str(other.id))
        self.assertEqual(r.status_code, 404)


class StageFlowTests(Base):
    def setUp(self):
        super().setUp()
        self.order = self.create_order().json()

    def sid(self, code):
        return self.stage(self.order, code)["id"]

    def refresh(self):
        self.order = self.client.get(f"/api/jobwork/orders/{self.order['id']}/", **self.H).json()

    def test_cannot_confirm_locked_stage(self):
        r = self.post(f"/api/jobwork/stages/{self.sid('DYEING')}/confirm/")
        self.assertEqual(r.status_code, 400)

    def test_full_flow_to_completed(self):
        for code in ["WEAVING", "DYEING", "PAINT_PRINT", "CUT_ASSEMBLY"]:
            r = self.post(f"/api/jobwork/stages/{self.sid(code)}/confirm/", {"completed_qty": "10"})
            self.assertEqual(r.status_code, 200, r.json())
            self.order = r.json()
        self.assertEqual(self.order["status"], "completed")
        self.assertTrue(all(s["status"] == "completed" for s in self.order["stages"]))
        self.assertEqual(self.order["stages"][0]["completed_by_name"], "admin")

    def test_confirm_unlocks_next_and_sets_in_progress(self):
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/").json()
        self.assertEqual(self.stage(r, "DYEING")["status"], "ready")
        self.assertEqual(self.stage(r, "PAINT_PRINT")["status"], "locked")
        self.assertEqual(r["status"], "in_progress")

    def test_confirm_twice_is_refused(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        self.assertEqual(self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/").status_code, 400)

    def test_skip_unlocks_next(self):
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/").json()
        r = self.post(f"/api/jobwork/stages/{self.sid('DYEING')}/skip/", {"skip_reason_type": "not_required"}).json()
        self.assertEqual(self.stage(r, "DYEING")["status"], "skipped")
        self.assertEqual(self.stage(r, "PAINT_PRINT")["status"], "ready")

    def test_skip_first_stage_keeps_order_pending(self):
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/skip/", {"skip_reason_type": "already_finished"}).json()
        self.assertEqual(self.stage(r, "DYEING")["status"], "ready")
        self.assertEqual(r["status"], "pending")

    def test_skip_other_needs_reason(self):
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/skip/", {"skip_reason_type": "other"})
        self.assertEqual(r.status_code, 400)

    def test_cannot_skip_every_stage(self):
        for code in ["WEAVING", "DYEING", "PAINT_PRINT"]:
            r = self.post(f"/api/jobwork/stages/{self.sid(code)}/skip/", {"skip_reason_type": "not_required"})
            self.assertEqual(r.status_code, 200)
        r = self.post(f"/api/jobwork/stages/{self.sid('CUT_ASSEMBLY')}/skip/", {"skip_reason_type": "not_required"})
        self.assertEqual(r.status_code, 400)

    def test_unskip(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/skip/", {"skip_reason_type": "not_required"})
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/unskip/").json()
        self.assertEqual(self.stage(r, "WEAVING")["status"], "ready")
        self.assertEqual(self.stage(r, "DYEING")["status"], "locked")

    def test_cannot_unskip_when_later_stage_finished(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/skip/", {"skip_reason_type": "not_required"})
        self.post(f"/api/jobwork/stages/{self.sid('DYEING')}/confirm/")
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/unskip/")
        self.assertEqual(r.status_code, 400)

    def test_edit_stage_quantity_and_unit(self):
        r = self.client.patch(
            f"/api/jobwork/stages/{self.sid('WEAVING')}/",
            {"planned_qty": "15", "uom": self.roll_uom.id, "notes": "use 2 looms"},
            format="json", **self.H,
        )
        self.assertEqual(r.status_code, 200, r.json())
        w = self.stage(r.json(), "WEAVING")
        self.assertEqual((D(w["planned_qty"]), w["uom_code"], w["notes"]), (D("15"), "ROLL", "use 2 looms"))

    def test_completed_stage_cannot_be_edited(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        r = self.client.patch(f"/api/jobwork/stages/{self.sid('WEAVING')}/", {"planned_qty": "5"},
                              format="json", **self.H)
        self.assertEqual(r.status_code, 400)

    def test_reopen(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        r = self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/reopen/").json()
        self.assertEqual(self.stage(r, "WEAVING")["status"], "ready")
        self.assertEqual(self.stage(r, "DYEING")["status"], "locked")
        self.assertEqual(r["status"], "pending")

    def test_cannot_reopen_when_later_stage_finished(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        self.post(f"/api/jobwork/stages/{self.sid('DYEING')}/confirm/")
        self.assertEqual(self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/reopen/").status_code, 400)

    def test_cancel_rules(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        self.assertEqual(self.post(f"/api/jobwork/orders/{self.order['id']}/cancel/").status_code, 400)

    def test_cancelled_order_blocks_stage_actions(self):
        self.post(f"/api/jobwork/orders/{self.order['id']}/cancel/", {"reason": "customer cancelled"})
        self.assertEqual(self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/").status_code, 400)
        self.refresh()
        self.assertEqual(self.order["status"], "cancelled")

    def test_activity_log(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        self.refresh()
        actions = [l["action"] for l in self.order["logs"]]
        self.assertIn("created", actions)
        self.assertIn("stage_confirmed", actions)

    def test_edit_order_quantities_before_start(self):
        r = self.client.patch(f"/api/jobwork/orders/{self.order['id']}/",
                              {"qty_from_stock": "300", "qty_for_job_work": "700", "delivery_mode": "full"},
                              format="json", **self.H)
        self.assertEqual(r.status_code, 200, r.json())
        self.assertEqual(D(r.json()["qty_for_job_work"]), D("700"))
        self.assertEqual(r.json()["delivery_mode"], "full")

    def test_edit_order_quantities_blocked_after_start(self):
        self.post(f"/api/jobwork/stages/{self.sid('WEAVING')}/confirm/")
        r = self.client.patch(f"/api/jobwork/orders/{self.order['id']}/", {"qty_for_job_work": "500"},
                              format="json", **self.H)
        self.assertEqual(r.status_code, 400)


class PermissionTests(Base):
    def setUp(self):
        super().setUp()
        self.order = self.create_order().json()
        self.weaving = self.stage(self.order, "WEAVING")["id"]

    def as_user(self, user):
        self.client.force_authenticate(user)

    def test_user_without_permission_is_refused(self):
        self.as_user(self.user_with("jobwork.view"))
        self.assertEqual(self.client.get("/api/jobwork/orders/", **self.H).status_code, 200)
        self.assertEqual(self.post(f"/api/jobwork/stages/{self.weaving}/confirm/").status_code, 403)
        self.assertEqual(self.create_order(job="1").status_code, 403)

    def test_confirm_permission_given_by_super_admin(self):
        u = self.user_with("jobwork.view", "jobwork.stage.confirm")
        JobWorkOrder.objects.get(pk=self.order["id"]).assigned_members.add(u)
        self.as_user(u)
        self.assertEqual(self.post(f"/api/jobwork/stages/{self.weaving}/confirm/").status_code, 200)

    def test_confirm_permission_does_not_allow_skip(self):
        self.as_user(self.user_with("jobwork.view", "jobwork.stage.confirm"))
        r = self.post(f"/api/jobwork/stages/{self.weaving}/skip/", {"skip_reason_type": "not_required"})
        self.assertEqual(r.status_code, 403)

    def test_master_permissions_are_enforced(self):
        self.as_user(self.user_with("jobwork.view"))
        r = self.post("/api/jobwork/categories/", {"name": "X", "code": "X", "sequence": 9})
        self.assertEqual(r.status_code, 403)

    def test_no_permission_at_all(self):
        self.as_user(self.user_with())
        self.assertEqual(self.client.get("/api/jobwork/orders/", **self.H).status_code, 403)


class ReservationTests(Base):
    def setUp(self):
        super().setUp()
        self.order = self.create_order().json()
        self.raw = Product.objects.create(
            company=self.company, product_code="RAW-1", name="Tape",
            category=self.product.category, product_type="raw", base_uom=self.uom,
        )
        self.res = StockReservation.objects.create(
            company=self.company, sales_order=self.so, sales_order_item=self.line,
            product=self.raw, uom=self.uom, reserved_qty=D("50"),
        )

    def test_list_and_release(self):
        rows = self.client.get(f"/api/jobwork/orders/{self.order['id']}/reservations/", **self.H).json()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["is_released"])

        r = self.post(f"/api/jobwork/orders/{self.order['id']}/release-reservations/", {})
        self.assertEqual(r.status_code, 200, r.json())
        self.assertEqual(r.json()["released_count"], 1)
        self.res.refresh_from_db()
        self.assertTrue(self.res.is_released)
        self.assertEqual(self.res.released_by, self.admin)

        # nothing left to release
        self.assertEqual(self.post(f"/api/jobwork/orders/{self.order['id']}/release-reservations/", {}).status_code, 400)

    def test_release_needs_permission(self):
        self.client.force_authenticate(self.user_with("jobwork.view", "jobwork.order.edit"))
        r = self.post(f"/api/jobwork/orders/{self.order['id']}/release-reservations/", {})
        self.assertEqual(r.status_code, 403)
        u_rel = self.user_with("jobwork.view", "jobwork.reservation.manage")
        JobWorkOrder.objects.get(pk=self.order["id"]).assigned_members.add(u_rel)
        self.client.force_authenticate(u_rel)
        r = self.post(f"/api/jobwork/orders/{self.order['id']}/release-reservations/", {})
        self.assertEqual(r.status_code, 200)

    def test_release_selected_only(self):
        other = StockReservation.objects.create(
            company=self.company, sales_order=self.so, sales_order_item=self.line,
            product=self.raw, uom=self.uom, reserved_qty=D("5"),
        )
        r = self.post(f"/api/jobwork/orders/{self.order['id']}/release-reservations/", {"reservation_ids": [other.id]})
        self.assertEqual(r.json()["released_count"], 1)
        self.res.refresh_from_db()
        self.assertFalse(self.res.is_released)


class MasterTests(Base):
    """Phase 1 – masters."""

    def cat(self, code):
        return JobWorkCategory.objects.get(code=code)

    def test_seed_creates_four_categories_in_order(self):
        rows = self.client.get("/api/jobwork/categories/", **self.H).json()["results"]
        self.assertEqual([r["sequence"] for r in rows], [1, 2, 3, 4])

    def test_type_worker_rate_flow(self):
        t = self.post("/api/jobwork/types/", {
            "category": self.cat("CUT_ASSEMBLY").id, "name": "Cut & Mount", "code": "cut_mount",
            "uom": self.uom.id, "default_rate": "0.14"})
        self.assertEqual(t.status_code, 201, t.json())
        self.assertEqual(t.json()["code"], "CUT_MOUNT")
        dup = self.post("/api/jobwork/types/", {
            "category": self.cat("CUT_ASSEMBLY").id, "name": "x", "code": "cut_mount", "uom": self.uom.id})
        self.assertEqual(dup.status_code, 400)

        w = self.post("/api/jobwork/workers/", {"name": "C.S. Zippers", "phone": "99",
                                                "categories": [self.cat("CUT_ASSEMBLY").id]})
        self.assertEqual(w.status_code, 201, w.json())
        self.assertEqual(w.json()["worker_code"], "JWK-0001")
        w2 = self.post("/api/jobwork/workers/", {"name": "Second", "phone": "98"})
        self.assertEqual(w2.json()["worker_code"], "JWK-0002")

        r = self.post("/api/jobwork/rates/", {"worker": w.json()["id"], "job_type": t.json()["id"],
                                              "rate": "0.6", "effective_date": "2026-01-01"})
        self.assertEqual(r.status_code, 201, r.json())
        cur = self.client.get(
            f"/api/jobwork/rates/current/?worker={w.json()['id']}&job_type={t.json()['id']}", **self.H).json()
        self.assertEqual((cur["source"], float(cur["rate"])), ("worker_rate", 0.6))
        cur2 = self.client.get(
            f"/api/jobwork/rates/current/?worker={w2.json()['id']}&job_type={t.json()['id']}", **self.H).json()
        self.assertEqual((cur2["source"], float(cur2["rate"])), ("default_rate", 0.14))

        bad = self.post("/api/jobwork/rates/", {"worker": w.json()["id"], "job_type": t.json()["id"],
                                                "rate": "-1", "effective_date": "2026-01-01"})
        self.assertEqual(bad.status_code, 400)

    def test_worker_code_not_reused_after_delete(self):
        w = self.post("/api/jobwork/workers/", {"name": "A", "phone": "1"}).json()
        self.client.delete(f"/api/jobwork/workers/{w['id']}/", **self.H)
        again = self.post("/api/jobwork/workers/", {"name": "B", "phone": "2"}).json()
        self.assertNotEqual(w["worker_code"], again["worker_code"])

    def test_roll_spec_one_per_item(self):
        a = self.post("/api/jobwork/roll-specs/", {"product": self.product.id, "inches_per_roll": "7200"})
        self.assertEqual(a.status_code, 201, a.json())
        self.assertEqual(D(a.json()["extra_percent"]), D("2"))
        b = self.post("/api/jobwork/roll-specs/", {"product": self.product.id, "inches_per_roll": "7200"})
        self.assertEqual(b.status_code, 400)
        c = self.post("/api/jobwork/roll-specs/", {"product": self.product.id, "inches_per_roll": "0"})
        self.assertEqual(c.status_code, 400)

    def test_category_used_in_orders_cannot_be_deleted(self):
        self.create_order()
        r = self.client.delete(f"/api/jobwork/categories/{self.cat('WEAVING').id}/", **self.H)
        self.assertEqual(r.status_code, 400)

    def test_worker_cannot_use_other_company_category(self):
        other = Company.objects.create(name="Other")
        self.admin.companies.add(other)
        r = self.client.post("/api/jobwork/workers/", {"name": "X", "phone": "1",
                             "categories": [self.cat("WEAVING").id]}, format="json",
                             HTTP_X_COMPANY_ID=str(other.id))
        self.assertEqual(r.status_code, 400)


class AdminRoleAndSetupTests(Base):
    """
    Real-life case: the company's 'admin' role was created long before Job Work,
    so it has no jobwork permissions.  The screen treats 'admin' as full access,
    so the API must do the same.
    """

    def admin_role_user(self, role_name="admin"):
        u = User.objects.create_user(f"adm{User.objects.count()}", password="x")
        u.companies.add(self.company)
        role, _ = Role.objects.get_or_create(name=role_name, company=self.company)
        UserRole.objects.create(user=u, role=role)
        return u

    def test_admin_role_without_permission_rows_can_use_masters(self):
        self.client.force_authenticate(self.admin_role_user())
        self.assertEqual(self.client.get("/api/jobwork/categories/", **self.H).status_code, 200)
        r = self.post("/api/jobwork/workers/", {"name": "Via admin role", "phone": "1"})
        self.assertEqual(r.status_code, 201, r.json())

    def test_admin_role_name_is_case_insensitive(self):
        self.client.force_authenticate(self.admin_role_user("Admin"))
        self.assertEqual(self.client.get("/api/jobwork/workers/", **self.H).status_code, 200)

    def test_admin_role_can_confirm_stages(self):
        order = self.create_order().json()
        self.client.force_authenticate(self.admin_role_user())
        sid = self.stage(order, "WEAVING")["id"]
        self.assertEqual(self.post(f"/api/jobwork/stages/{sid}/confirm/").status_code, 200)

    def test_other_role_still_needs_permission(self):
        self.client.force_authenticate(self.user_with())
        r = self.client.get("/api/jobwork/workers/", **self.H)
        self.assertEqual(r.status_code, 403)
        self.assertIn("jobwork.view", r.json()["detail"])

    def test_missing_company_header_gives_clear_message(self):
        r = self.client.get("/api/jobwork/workers/")
        self.assertEqual(r.status_code, 403)

    def test_status_endpoint_for_user_without_permission(self):
        self.client.force_authenticate(self.user_with())
        r = self.client.get("/api/jobwork/status/", **self.H)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertFalse(d["is_admin"])
        self.assertFalse(d["access"]["jobwork.view"])
        self.assertTrue(d["permissions_ready"])
        self.assertEqual(d["categories_count"], 4)

    def test_setup_runs_for_admin_and_is_repeatable(self):
        JobWorkCategory.all_objects.all().delete()
        Permission.objects.filter(code__startswith="jobwork.").delete()
        role_user = self.admin_role_user()
        self.client.force_authenticate(role_user)

        st = self.client.get("/api/jobwork/status/", **self.H).json()
        self.assertFalse(st["permissions_ready"])
        self.assertEqual(st["categories_count"], 0)

        r = self.post("/api/jobwork/setup/")
        self.assertEqual(r.status_code, 200, r.json())
        self.assertEqual(len(r.json()["permissions_created"]), 8)
        self.assertEqual(len(r.json()["categories_created"]), 4)
        self.assertEqual(r.json()["admin_roles_updated"], 1)

        again = self.post("/api/jobwork/setup/").json()
        self.assertEqual((again["permissions_created"], again["categories_created"]), ([], []))

        # admin role now really owns the permission rows (not only the bypass)
        role = Role.objects.get(company=self.company, name="admin")
        self.assertEqual(role.permissions.filter(code__startswith="jobwork.").count(), 8)

    def test_setup_refused_for_normal_user(self):
        self.client.force_authenticate(self.user_with("jobwork.view"))
        self.assertEqual(self.post("/api/jobwork/setup/").status_code, 403)

    def test_setup_does_not_touch_existing_categories(self):
        cat = JobWorkCategory.objects.get(code="WEAVING")
        cat.name = "My Weaving"
        cat.save()
        self.post("/api/jobwork/setup/")
        self.assertEqual(JobWorkCategory.objects.count(), 4)
        self.assertEqual(JobWorkCategory.objects.get(code="WEAVING").name, "My Weaving")


class OperationalOverhaulTests(Base):
    """End-to-end tests for Phases 3-7 operational overhaul, RBAC, shortage math, billing, and analytics."""

    def setUp(self):
        super().setUp()
        from apps.bom.models import BOM, BOMItem
        from apps.suppliers.models import Supplier

        self.cat_weaving = JobWorkCategory.objects.get(code="WEAVING")
        self.cat_cut = JobWorkCategory.objects.get(code="CUT_ASSEMBLY")
        self.jtype = self.post(
            "/api/jobwork/types/",
            {
                "category": self.cat_weaving.id,
                "name": "Zipper Weaving",
                "code": "ZW",
                "uom": self.uom.id,
                "default_rate": "2.50",
            },
        ).json()
        self.worker = self.post(
            "/api/jobwork/workers/",
            {
                "name": "Murugan Works",
                "phone": "9876543210",
                "categories": [self.cat_weaving.id, self.cat_cut.id],
            },
        ).json()
        self.post(
            "/api/jobwork/rates/",
            {
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "rate": "3.00",
                "effective_date": "2026-01-01",
            },
        )
        self.raw_product = Product.objects.create(
            company=self.company,
            product_code="RAW-ROLL",
            name="Raw Tape Roll",
            category=self.product.category,
            product_type="raw_material",
            base_uom=self.roll_uom,
        )
        Stock.objects.create(
            company=self.company,
            product=self.raw_product,
            warehouse=self.wh1,
            uom=self.roll_uom,
            quantity=D("50"),
        )
        self.post(
            "/api/jobwork/roll-specs/",
            {
                "product": self.product.id,
                "inches_per_roll": "1000",
                "open_end_margin_inches": "1.00",
                "close_end_margin_inches": "2.00",
                "extra_percent": "5.00",
            },
        )
        bom = BOM.objects.create(
            company=self.company,
            item=self.product,
            bom_code="BOM-ZIP-1",
            is_active=True,
        )
        BOMItem.objects.create(
            bom=bom,
            raw_material=self.raw_product,
            uom="ROLL",
            weight_grams=D("0.10"),
        )
        self.supplier = Supplier.objects.create(
            company=self.company,
            supplier_code="SUP-JW-1",
            name="Murugan External Unit",
            phone="9876543210",
        )
        self.order = self.create_order(job="100").json()
        self.weaving_stage_id = self.stage(self.order, "WEAVING")["id"]

    def test_operations_rbac_enforced_strictly(self):
        # User with zero permissions is denied even on GET
        u_none = self.user_with()
        self.client.force_authenticate(u_none)
        self.assertEqual(self.client.get("/api/jobwork/operations/assignments/", **self.H).status_code, 403)
        self.assertEqual(self.client.get("/api/jobwork/dashboard/", **self.H).status_code, 403)

        # Viewer can read operations & dashboard, but cannot POST
        u_view = self.user_with("jobwork.view")
        self.client.force_authenticate(u_view)
        self.assertEqual(self.client.get("/api/jobwork/operations/assignments/", **self.H).status_code, 200)
        self.assertEqual(self.client.get("/api/jobwork/dashboard/", **self.H).status_code, 200)
        r = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": self.weaving_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "50",
            },
        )
        self.assertEqual(r.status_code, 403)

    def test_auto_rate_assign_cancel_and_confirm_stage(self):
        # Assign without rate -> auto-picks worker rate 3.00
        a = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": self.weaving_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "40",
            },
        )
        self.assertEqual(a.status_code, 201, a.json())
        self.assertEqual(D(a.json()["rate"]), D("3.00"))

        # Cancel open assignment -> stage returns to ready and can be confirmed
        c = self.post(f"/api/jobwork/operations/assignments/{a.json()['id']}/cancel/", {"reason": "Reassign"})
        self.assertEqual(c.status_code, 200, c.json())
        self.assertEqual(c.json()["status"], "cancelled")
        conf = self.post(f"/api/jobwork/stages/{self.weaving_stage_id}/confirm/")
        self.assertEqual(conf.status_code, 200, conf.json())

    def test_partial_receipts_no_duplicate_shortage_and_bill_lifecycle(self):
        # 1. Assign 100 pcs
        a = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": self.weaving_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "100",
            },
        ).json()

        # 2. Issue 10 rolls with deduction rate 50/roll and transport metadata
        iss = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": a["id"],
                "warehouse": self.wh1.id,
                "transport_name": "KPN Parcel",
                "lr_number": "LR-901",
                "vehicle_number": "TN-39-AB-1234",
                "lines": [
                    {
                        "product": self.raw_product.id,
                        "uom": self.roll_uom.id,
                        "qty": "10",
                        "rolls_issued": "10",
                        "deduction_rate": "50",
                    }
                ],
            },
        )
        self.assertEqual(iss.status_code, 201, iss.json())
        self.assertEqual(iss.json()["transport_name"], "KPN Parcel")
        self.assertEqual(Stock.objects.get(warehouse=self.wh1, product=self.raw_product).quantity, D("40"))

        # 3. Partial receipt #1: 50 good pcs using 4 rolls -> NO shortage should be charged mid-assignment
        r1 = self.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": a["id"],
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "50",
                "waste_qty": "2",
                "rolls_used": "4",
            },
        )
        self.assertEqual(r1.status_code, 201, r1.json())
        shortages_mid = self.client.get("/api/jobwork/operations/shortages/", **self.H).json()
        self.assertEqual(len(shortages_mid), 0)

        # 4. Final receipt #2: 50 good pcs using 4 rolls -> cumulative 8 used vs 10 issued = 2 rolls short (₹100)
        r2 = self.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": a["id"],
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "50",
                "rolls_used": "4",
            },
        )
        self.assertEqual(r2.status_code, 201, r2.json())
        shortages_end = self.client.get("/api/jobwork/operations/shortages/", **self.H).json()
        self.assertEqual(len(shortages_end), 1)
        self.assertEqual(D(shortages_end[0]["shortage_qty"]), D("2"))
        self.assertEqual(D(shortages_end[0]["deduction_amount"]), D("100"))

        # 5. Create Bill with 5% GST and 2% TDS -> gross 300, ded 100, net 200, gst 10, tds 4, payable 206
        b = self.post(
            "/api/jobwork/operations/bills/",
            {
                "worker": self.worker["id"],
                "receipt_ids": [r1.json()["id"], r2.json()["id"]],
                "gst_percent": "5",
                "tds_percent": "2",
            },
        )
        self.assertEqual(b.status_code, 201, b.json())
        bd = b.json()
        self.assertEqual(D(bd["gross_amount"]), D("300"))
        self.assertEqual(D(bd["deduction_amount"]), D("100"))
        self.assertEqual(D(bd["gst_amount"]), D("10"))
        self.assertEqual(D(bd["tds_amount"]), D("4"))
        self.assertEqual(D(bd["payable_amount"]), D("206"))

        # 6. Waive shortage while bill is draft -> bill auto-recalculates (ded=0, net=300, gst=15, tds=6, payable=309)
        w = self.post(f"/api/jobwork/operations/shortages/{shortages_end[0]['id']}/waive/", {"reason": "Process loss"})
        self.assertEqual(w.status_code, 200, w.json())
        bd2 = self.client.get(f"/api/jobwork/operations/bills/{bd['id']}/", **self.H).json()
        self.assertEqual(D(bd2["deduction_amount"]), D("0"))
        self.assertEqual(D(bd2["payable_amount"]), D("309"))

        # 7. Cancel draft bill -> receipts become re-billable; then create, approve & pay
        cb = self.post(f"/api/jobwork/operations/bills/{bd['id']}/cancel/", {"reason": "Rate revision"})
        self.assertEqual(cb.status_code, 200)
        b2 = self.post(
            "/api/jobwork/operations/bills/",
            {"worker": self.worker["id"], "receipt_ids": [r1.json()["id"], r2.json()["id"]]},
        ).json()
        ap = self.post(f"/api/jobwork/operations/bills/{b2['id']}/approve/")
        self.assertEqual(ap.status_code, 200)
        self.assertEqual(ap.json()["status"], "approved")
        pd = self.post(
            f"/api/jobwork/operations/bills/{b2['id']}/pay/",
            {"payment_mode": "NEFT", "payment_reference": "UTR-9988"},
        )
        self.assertEqual(pd.status_code, 200)
        self.assertEqual(pd.json()["status"], "paid")
        self.assertEqual(pd.json()["payment_reference"], "UTR-9988")

    def test_cutting_job_sheet_with_zip_margins_and_dashboard_and_delivery_link(self):
        # Open-end margin (+1") on 100 pcs * (8 + 1) = 900 in / 1000 in/roll = 0.9 rolls, +5% extra = 0.945
        sh = self.post(
            "/api/jobwork/operations/sheets/",
            {"stage": self.weaving_stage_id, "cut_length_inches": "8", "zip_end_type": "open_end"},
        )
        self.assertEqual(sh.status_code, 200, sh.json())
        self.assertEqual(D(sh.json()["margin_inches"]), D("1.00"))
        self.assertEqual(D(sh.json()["total_inches"]), D("900.00"))
        self.assertEqual(D(sh.json()["rolls_with_extra"]), D("0.945"))

        # Fetch single sheet by stage id for print view
        sh_detail = self.client.get(f"/api/jobwork/operations/sheets/{self.weaving_stage_id}/", **self.H)
        self.assertEqual(sh_detail.status_code, 200)
        self.assertEqual(len(sh_detail.json()["lines"]), 1)

        # Link legacy Delivery JobWorkChallan to JobWorkOrder
        dc = self.post(
            "/api/delivery/job-work-dc/",
            {
                "dc_date": "2026-12-24",
                "warehouse": self.wh1.id,
                "supplier": self.supplier.id,
                "job_work_order": self.order["id"],
                "items": [{"product": self.raw_product.id, "uom": self.roll_uom.id, "quantity_sent": "5", "remarks": ""}],
            },
        )
        self.assertEqual(dc.status_code, 201, dc.json())
        dc_list = self.client.get(
            f"/api/delivery/job-work-dc/?job_work_order={self.order['id']}", **self.H
        ).json()
        rows = dc_list["results"] if isinstance(dc_list, dict) else dc_list
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["job_work_order_number"], self.order["order_number"])

        # Order detail includes delivery_challans and stage job_sheet
        detail = self.client.get(f"/api/jobwork/orders/{self.order['id']}/", **self.H).json()
        self.assertEqual(len(detail["delivery_challans"]), 1)
        self.assertIsNotNone(self.stage(detail, "WEAVING")["job_sheet"])

        # Dashboard returns KPIs, stage pipeline, and linked_delivery_challans == 1
        dash = self.client.get("/api/jobwork/dashboard/", **self.H).json()
        self.assertEqual(dash["orders"]["total"], 1)
        self.assertEqual(dash["operations"]["linked_delivery_challans"], 1)
        self.assertEqual(len(dash["stage_pipeline"]), 4)
        self.assertIn("daily_trend", dash)
        self.assertIn("member_workload", dash)

    def test_member_allocation_and_strict_visibility_isolation(self):
        # Create two non-admin company members with view + edit permissions
        m1 = self.user_with("jobwork.view", "jobwork.order.edit")
        m2 = self.user_with("jobwork.view", "jobwork.order.edit")

        # Super admin can list allocatable company members; non-admin gets 403
        members_res = self.client.get("/api/jobwork/members/", **self.H)
        self.assertEqual(members_res.status_code, 200)
        member_ids = {m["id"] for m in members_res.json()}
        self.assertIn(m1.id, member_ids)
        self.assertIn(m2.id, member_ids)

        # Create a second order allocated directly to m2 at creation
        order_b = self.create_order(
            job="80",
            order_date="2026-12-20",
            assigned_members=[m2.id],
        ).json()
        self.assertEqual(order_b["order_date"], "2026-12-20")
        self.assertEqual(order_b["assigned_members"], [m2.id])

        # Allocate self.order (Order A) to m1 via allocate-members endpoint
        alloc_res = self.post(
            f"/api/jobwork/orders/{self.order['id']}/allocate-members/",
            {"member_ids": [m1.id]},
        )
        self.assertEqual(alloc_res.status_code, 200, alloc_res.json())
        self.assertEqual(alloc_res.json()["assigned_members"], [m1.id])

        # Create an assignment under Order A and one under Order B
        a1 = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": self.weaving_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "25",
                "assigned_date": "2026-12-18",
            },
        ).json()
        b_stage_id = self.stage(order_b, "WEAVING")["id"]
        a2 = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": b_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "20",
                "assigned_date": "2026-12-21",
            },
        ).json()

        # Super admin sees both orders and member_workload breakdown
        admin_orders = self.client.get("/api/jobwork/orders/", **self.H).json()["results"]
        self.assertEqual(len(admin_orders), 2)
        admin_dash = self.client.get("/api/jobwork/dashboard/", **self.H).json()
        self.assertTrue(admin_dash["is_admin_scope"])
        self.assertEqual(admin_dash["orders"]["total"], 2)
        self.assertGreaterEqual(len(admin_dash["member_workload"]), 2)

        # Member 1 sees ONLY Order A and Assignment 1; gets 404 on Order B & 403 on allocate-members / members list
        self.client.force_authenticate(m1)
        self.assertEqual(self.client.get("/api/jobwork/members/", **self.H).status_code, 403)
        self.assertEqual(
            self.post(
                f"/api/jobwork/orders/{self.order['id']}/allocate-members/",
                {"member_ids": [m1.id, m2.id]},
            ).status_code,
            403,
        )
        m1_orders = self.client.get("/api/jobwork/orders/", **self.H).json()["results"]
        self.assertEqual([o["id"] for o in m1_orders], [self.order["id"]])
        self.assertEqual(self.client.get(f"/api/jobwork/orders/{order_b['id']}/", **self.H).status_code, 404)

        m1_assigns = self.client.get("/api/jobwork/operations/assignments/", **self.H).json()
        self.assertEqual([x["id"] for x in m1_assigns], [a1["id"]])
        self.assertEqual(
            self.client.get(f"/api/jobwork/operations/assignments/{a2['id']}/", **self.H).status_code,
            404,
        )
        # m1 cannot create an assignment on Order B
        forbid_assign = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": b_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "10",
            },
        )
        self.assertEqual(forbid_assign.status_code, 403)

        # m1 dashboard only counts their allocated order
        m1_dash = self.client.get("/api/jobwork/dashboard/", **self.H).json()
        self.assertFalse(m1_dash["is_admin_scope"])
        self.assertEqual(m1_dash["orders"]["total"], 1)
        self.assertEqual(m1_dash["member_workload"], [])

    def test_explicit_dates_and_date_range_filters_and_chart_analytics(self):
        # Create two dated orders
        o1 = self.create_order(job="40", order_date="2026-12-01").json()
        o2 = self.create_order(job="60", order_date="2026-12-15").json()

        # Filter orders by date_from / date_to
        dec1_to_10 = self.client.get(
            "/api/jobwork/orders/?date_from=2026-12-01&date_to=2026-12-10", **self.H
        ).json()["results"]
        self.assertEqual([o["id"] for o in dec1_to_10], [o1["id"]])

        # Create dated assignment, issue, receipt, sheet, bill, and delivery DC
        s1_id = self.stage(o1, "WEAVING")["id"]
        s2_id = self.stage(o2, "WEAVING")["id"]
        a1 = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": s1_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "40",
                "assigned_date": "2026-12-02",
            },
        ).json()
        self.assertEqual(a1["assigned_date"], "2026-12-02")

        a2 = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": s2_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "60",
                "assigned_date": "2026-12-16",
            },
        ).json()

        # Filter assignments by date range
        filtered_a = self.client.get(
            "/api/jobwork/operations/assignments/?date_from=2026-12-10&date_to=2026-12-20", **self.H
        ).json()
        self.assertEqual([x["id"] for x in filtered_a], [a2["id"]])

        # Sheet with explicit sheet_date & filter
        sh = self.post(
            "/api/jobwork/operations/sheets/",
            {"stage": s1_id, "cut_length_inches": "6", "sheet_date": "2026-12-03"},
        ).json()
        self.assertEqual(sh["sheet_date"], "2026-12-03")
        self.assertEqual(
            len(self.client.get("/api/jobwork/operations/sheets/?date_from=2026-12-01&date_to=2026-12-05", **self.H).json()),
            1,
        )
        self.assertEqual(
            len(self.client.get("/api/jobwork/operations/sheets/?date_from=2026-12-10", **self.H).json()),
            0,
        )

        # Delivery DC date filter
        self.post(
            "/api/delivery/job-work-dc/",
            {
                "dc_date": "2026-12-04",
                "warehouse": self.wh1.id,
                "supplier": self.supplier.id,
                "job_work_order": o1["id"],
                "items": [{"product": self.raw_product.id, "uom": self.roll_uom.id, "quantity_sent": "2", "remarks": ""}],
            },
        )
        dc_hit = self.client.get("/api/delivery/job-work-dc/?date_from=2026-12-01&date_to=2026-12-05", **self.H).json()
        dc_miss = self.client.get("/api/delivery/job-work-dc/?date_from=2026-12-10", **self.H).json()
        self.assertEqual(len(dc_hit["results"] if isinstance(dc_hit, dict) else dc_hit), 1)
        self.assertEqual(len(dc_miss["results"] if isinstance(dc_miss, dict) else dc_miss), 0)

        # Dashboard date range filter scopes orders & returns daily_trend
        dash_filtered = self.client.get(
            "/api/jobwork/dashboard/?date_from=2026-12-01&date_to=2026-12-10", **self.H
        ).json()
        self.assertEqual(dash_filtered["orders"]["total"], 1)
        self.assertEqual(dash_filtered["date_from"], "2026-12-01")
        self.assertEqual(dash_filtered["date_to"], "2026-12-10")
        self.assertTrue(any(d["date"] == "2026-12-01" and d["orders"] == 1 for d in dash_filtered["daily_trend"]))

    def test_warehouse_and_manager_individual_login_and_status_updates(self):
        # Plain company users with NO manually assigned jobwork permissions
        wh_user = self.user_with()
        mgr_user = self.user_with()
        other_user = self.user_with()

        # Admin creates two orders, allocating order 1 to wh_user (Warehouse) and mgr_user (Manager)
        o1 = self.create_order(
            qty_for_job_work="40",
            warehouse_members=[wh_user.id],
            manager_members=[mgr_user.id],
        ).json()
        o2 = self.create_order(qty_for_job_work="60").json()

        self.assertEqual(o1["warehouse_members"], [wh_user.id])
        self.assertEqual(o1["manager_members"], [mgr_user.id])
        self.assertEqual(set(o1["assigned_members"]), {wh_user.id, mgr_user.id})

        # Warehouse user automatically receives scoped jobwork permissions on login
        self.assertIn("jobwork.view", wh_user.get_all_permissions(self.company))
        self.assertIn("jobwork.order.edit", wh_user.get_all_permissions(self.company))
        self.assertNotIn("jobwork.stage.confirm", wh_user.get_all_permissions(self.company))

        # Manager user automatically receives stage confirm permission too
        self.assertIn("jobwork.stage.confirm", mgr_user.get_all_permissions(self.company))

        # Warehouse login sees ONLY order 1, can update warehouse status, CANNOT update manager status
        self.client.force_authenticate(wh_user)
        wh_status_info = self.client.get("/api/jobwork/status/", **self.H).json()
        self.assertTrue(wh_status_info["allocation_roles"]["is_warehouse_member"])
        self.assertEqual(wh_status_info["allocation_roles"]["allocated_order_count"], 1)

        wh_orders = self.client.get("/api/jobwork/orders/", **self.H).json()["results"]
        self.assertEqual([o["id"] for o in wh_orders], [o1["id"]])
        self.assertEqual(wh_orders[0]["my_allocation_roles"], ["warehouse"])

        upd_wh = self.post(
            f"/api/jobwork/orders/{o1['id']}/update-status/",
            {"scope": "warehouse", "status": "material_ready", "note": "Tape rolls staged in Bay 2"},
        )
        self.assertEqual(upd_wh.status_code, 200, upd_wh.json())
        self.assertEqual(upd_wh.json()["warehouse_status"], "material_ready")
        self.assertEqual(upd_wh.json()["warehouse_status_note"], "Tape rolls staged in Bay 2")
        self.assertEqual(upd_wh.json()["status"], "in_progress")

        # Warehouse user blocked from updating Manager status
        bad_mgr = self.post(
            f"/api/jobwork/orders/{o1['id']}/update-status/",
            {"scope": "manager", "status": "in_progress"},
        )
        self.assertEqual(bad_mgr.status_code, 400)

        # Warehouse user cannot access unallocated order 2
        self.assertEqual(self.client.get(f"/api/jobwork/orders/{o2['id']}/", **self.H).status_code, 404)

        # Manager login sees ONLY order 1, can update manager status, CANNOT update warehouse status
        self.client.force_authenticate(mgr_user)
        mgr_orders = self.client.get("/api/jobwork/orders/", **self.H).json()["results"]
        self.assertEqual([o["id"] for o in mgr_orders], [o1["id"]])
        self.assertEqual(mgr_orders[0]["my_allocation_roles"], ["manager"])

        upd_mgr = self.post(
            f"/api/jobwork/orders/{o1['id']}/update-status/",
            {"scope": "manager", "status": "qc_pending", "note": "Weaving finished, awaiting QC"},
        )
        self.assertEqual(upd_mgr.status_code, 200, upd_mgr.json())
        self.assertEqual(upd_mgr.json()["manager_status"], "qc_pending")
        self.assertEqual(upd_mgr.json()["manager_status_note"], "Weaving finished, awaiting QC")

        bad_wh = self.post(
            f"/api/jobwork/orders/{o1['id']}/update-status/",
            {"scope": "warehouse", "status": "dispatched"},
        )
        self.assertEqual(bad_wh.status_code, 400)

        # Unallocated user is denied access completely
        self.client.force_authenticate(other_user)
        self.assertEqual(self.client.get("/api/jobwork/orders/", **self.H).status_code, 403)

    def test_admin_force_place_order_and_force_issue_without_stock(self):
        # Direct Force Place Order when product has 0 stock and no Sales Order
        self.client.force_authenticate(self.admin)
        wh_user = self.user_with()
        forced = self.post(
            "/api/jobwork/orders/",
            {
                "product": self.product.id,
                "uom": self.uom.id,
                "qty_for_job_work": "250",
                "delivery_mode": "full",
                "force_order": True,
                "force_reason": "Urgent buyer commitment — stock unavailable, procure in parallel",
                "warehouse_members": [wh_user.id],
            },
        )
        self.assertEqual(forced.status_code, 201, forced.json())
        fd = forced.json()
        self.assertTrue(fd["is_forced_order"])
        self.assertIsNone(fd["sales_order"])
        self.assertEqual(fd["customer_name"], "Direct / Force Order")
        self.assertEqual(fd["force_reason"], "Urgent buyer commitment — stock unavailable, procure in parallel")

        # Non-admin cannot force-place an order
        non_admin = self.user_with("jobwork.view", "jobwork.order.create")
        self.client.force_authenticate(non_admin)
        denied_order = self.post(
            "/api/jobwork/orders/",
            {
                "product": self.product.id,
                "uom": self.uom.id,
                "qty_for_job_work": "10",
                "force_order": True,
                "force_reason": "Try bypass",
            },
        )
        self.assertEqual(denied_order.status_code, 400)

        # Assign worker on forced order, then test Force Issue when warehouse has 0 stock
        self.client.force_authenticate(self.admin)
        stage_id = self.stage(fd, "WEAVING")["id"]
        assign_res = self.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "100",
            },
        ).json()

        # Clear warehouse stock of raw_product to 0 so normal issue fails
        Stock.objects.filter(company=self.company, warehouse=self.wh1, product=self.raw_product).delete()

        # Normal issue must fail with insufficient stock
        normal_issue = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": assign_res["id"],
                "warehouse": self.wh1.id,
                "lines": [{"product": self.raw_product.id, "uom": self.roll_uom.id, "qty": "15"}],
            },
        )
        self.assertEqual(normal_issue.status_code, 400)

        # Non-admin cannot force issue
        self.client.force_authenticate(wh_user)
        denied_issue = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": assign_res["id"],
                "warehouse": self.wh1.id,
                "force_issue": True,
                "force_reason": "Not admin",
                "lines": [{"product": self.raw_product.id, "uom": self.roll_uom.id, "qty": "15"}],
            },
        )
        self.assertEqual(denied_issue.status_code, 400)

        # Admin force-issue succeeds, records exact shortage_qty=15, does not corrupt stock negative
        self.client.force_authenticate(self.admin)
        forced_issue = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": assign_res["id"],
                "warehouse": self.wh1.id,
                "force_issue": True,
                "force_reason": "Material arriving today afternoon",
                "lines": [{"product": self.raw_product.id, "uom": self.roll_uom.id, "qty": "15"}],
            },
        )
        self.assertEqual(forced_issue.status_code, 201, forced_issue.json())
        fi = forced_issue.json()
        self.assertTrue(fi["is_forced"])
        self.assertEqual(fi["force_reason"], "Material arriving today afternoon")
        self.assertEqual(D(fi["lines"][0]["shortage_qty"]), D("15"))
        self.assertFalse(Stock.objects.filter(company=self.company, warehouse=self.wh1, product=self.raw_product, quantity__lt=0).exists())

    def test_external_and_internal_job_work_modes(self):
        from apps.inventory.models import Department

        self.client.force_authenticate(self.admin)
        dept = Department.objects.create(
            company=self.company,
            warehouse=self.wh1,
            name="In-House Cutting Floor",
            code="CUT-FL",
        )
        ext_o = self.create_order(qty_for_job_work="30", job_work_mode="external").json()
        int_o = self.create_order(
            qty_for_job_work="50", job_work_mode="internal", department=dept.id
        ).json()

        self.assertEqual(ext_o["job_work_mode"], "external")
        self.assertEqual(ext_o["job_work_mode_display"], "External Job Work")
        self.assertEqual(int_o["job_work_mode"], "internal")
        self.assertEqual(int_o["job_work_mode_display"], "Internal Job Work")
        self.assertEqual(int_o["department"], dept.id)
        self.assertEqual(int_o["department_name"], "In-House Cutting Floor")

        ext_list = self.client.get("/api/jobwork/orders/?job_work_mode=external", **self.H).json()["results"]
        int_list = self.client.get("/api/jobwork/orders/?job_work_mode=internal", **self.H).json()["results"]
        ext_ids = [o["id"] for o in ext_list]
        self.assertIn(ext_o["id"], ext_ids)
        self.assertNotIn(int_o["id"], ext_ids)
        self.assertEqual([o["id"] for o in int_list], [int_o["id"]])

        dash_all = self.client.get("/api/jobwork/dashboard/", **self.H).json()
        self.assertEqual(dash_all["orders"]["external"], len(ext_ids))
        self.assertEqual(dash_all["orders"]["internal"], 1)

        dash_int = self.client.get("/api/jobwork/dashboard/?job_work_mode=internal", **self.H).json()
        self.assertEqual(dash_int["orders"]["total"], 1)
        self.assertEqual(dash_int["orders"]["external"], len(ext_ids))
        self.assertEqual(dash_int["orders"]["internal"], 1)

    def test_midway_migration_internal_and_external(self):
        from apps.inventory.models import Department

        self.client.force_authenticate(self.admin)
        dept = Department.objects.create(
            company=self.company,
            warehouse=self.wh1,
            name="Assembly Floor",
            code="ASM-FL",
        )

        # 1. Start an Internal Job Work order for 60 pcs and complete Stage 1
        int_o = self.create_order(
            qty_for_job_work="60", job_work_mode="internal", department=dept.id
        ).json()
        stage1_id = int_o["stages"][0]["id"]
        c_res = self.client.post(
            f"/api/jobwork/stages/{stage1_id}/confirm/",
            {"completed_qty": "60", "remarks": "Done internally"},
            format="json",
            **self.H,
        )
        self.assertEqual(c_res.status_code, 200, c_res.content)

        # 2. Halfway through, split-migrate 30 pcs from Internal -> External
        split_res = self.client.post(
            f"/api/jobwork/orders/{int_o['id']}/migrate-mode/",
            {
                "target_mode": "external",
                "migration_type": "split",
                "migrate_qty": "30",
                "reason": "Machine overload — outsourcing half to vendor",
            },
            format="json",
            **self.H,
        )
        self.assertEqual(split_res.status_code, 200, split_res.content)
        payload = split_res.json()
        parent = payload["order"]
        child = payload["migrated_order"]
        self.assertIsNotNone(child)
        self.assertEqual(parent["job_work_mode"], "internal")
        self.assertEqual(D(parent["qty_for_job_work"]), D("30"))
        self.assertEqual(len(parent["migrated_orders"]), 1)
        self.assertEqual(parent["migrated_orders"][0]["id"], child["id"])

        self.assertEqual(child["job_work_mode"], "external")
        self.assertEqual(child["migrated_from_order"], parent["id"])
        self.assertEqual(child["migrated_from_order_number"], parent["order_number"])
        self.assertEqual(child["migrated_from_mode"], "internal")
        self.assertEqual(D(child["qty_for_job_work"]), D("30"))
        # Stage 1 (already completed on parent) is auto-skipped as already_finished; Stage 2 is ready
        self.assertEqual(child["stages"][0]["status"], "skipped")
        self.assertEqual(child["stages"][0]["skip_reason_type"], "already_finished")
        self.assertEqual(child["stages"][1]["status"], "ready")

        # 3. Same in reverse: migrate the External child order in-place back to Internal
        switch_res = self.client.post(
            f"/api/jobwork/orders/{child['id']}/migrate-mode/",
            {
                "target_mode": "internal",
                "migration_type": "switch",
                "department": dept.id,
                "reason": "Vendor delayed — pulling back in-house",
            },
            format="json",
            **self.H,
        )
        self.assertEqual(switch_res.status_code, 200, switch_res.content)
        switched = switch_res.json()["order"]
        self.assertIsNone(switch_res.json()["migrated_order"])
        self.assertEqual(switched["job_work_mode"], "internal")
        self.assertEqual(switched["migrated_from_mode"], "external")
        self.assertEqual(switched["department"], dept.id)

        # 4. Guardrails: cannot migrate to same mode
        bad = self.client.post(
            f"/api/jobwork/orders/{switched['id']}/migrate-mode/",
            {"target_mode": "internal", "migration_type": "switch"},
            format="json",
            **self.H,
        )
        self.assertEqual(bad.status_code, 400)

    def test_multi_term_payments_and_accounts_ledger(self):
        self.client.force_authenticate(self.admin)

        # 1. Assign worker & receive 100 pcs @ ₹10 = ₹1000 billable
        asn = self.client.post(
            "/api/jobwork/operations/assignments/",
            {
                "stage": self.weaving_stage_id,
                "worker": self.worker["id"],
                "job_type": self.jtype["id"],
                "assigned_qty": "100",
                "rate": "10",
            },
            format="json",
            **self.H,
        ).json()

        # 2. Set 3-term payment schedule on the Work Order (30% / 40% / 30%)
        terms_res = self.client.post(
            f"/api/jobwork/orders/{self.order['id']}/payment-terms/",
            {
                "terms": [
                    {"term_label": "Term 1 - 30% Advance", "percentage": "30", "planned_amount": "300", "worker": self.worker["id"]},
                    {"term_label": "Term 2 - 40% Mid Payment", "percentage": "40", "planned_amount": "400", "worker": self.worker["id"]},
                    {"term_label": "Term 3 - 30% Final", "percentage": "30", "planned_amount": "300", "worker": self.worker["id"]},
                ]
            },
            format="json",
            **self.H,
        )
        self.assertEqual(terms_res.status_code, 200, terms_res.content)
        terms = terms_res.json()["terms"]
        self.assertEqual(len(terms), 3)

        # 3. Record Term 1 Advance directly against Work Order
        adv_res = self.client.post(
            "/api/jobwork/operations/payments/",
            {
                "job_order": self.order["id"],
                "worker": self.worker["id"],
                "payment_term": terms[0]["id"],
                "payment_type": "advance",
                "term_label": "Term 1 - 30% Advance",
                "amount": "300",
                "payment_mode": "NEFT",
                "payment_reference": "UTR-ADV-001",
            },
            format="json",
            **self.H,
        )
        self.assertEqual(adv_res.status_code, 201, adv_res.content)

        # 4. Receive 100 pcs, create & approve Worker Bill for ₹1000
        rcpt = self.client.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": asn["id"],
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "100",
            },
            format="json",
            **self.H,
        ).json()
        bill = self.client.post(
            "/api/jobwork/operations/bills/",
            {"worker": self.worker["id"], "receipt_ids": [rcpt["id"]]},
            format="json",
            **self.H,
        ).json()
        self.assertEqual(
            self.client.post(
                f"/api/jobwork/operations/bills/{bill['id']}/approve/", {}, format="json", **self.H
            ).status_code,
            200,
        )

        # 5. Pay Bill Term 2 (partial ₹400) -> status becomes partially_paid, balance ₹600
        p1_res = self.client.post(
            f"/api/jobwork/operations/bills/{bill['id']}/pay/",
            {
                "amount": "400",
                "term_label": "Term 2 - 40% Mid Payment",
                "payment_term": terms[1]["id"],
                "payment_mode": "UPI",
                "payment_reference": "UPI-400",
            },
            format="json",
            **self.H,
        )
        self.assertEqual(p1_res.status_code, 200, p1_res.content)
        b1 = p1_res.json()
        self.assertEqual(b1["status"], "partially_paid")
        self.assertEqual(D(b1["paid_amount"]), D("400"))
        self.assertEqual(D(b1["balance_amount"]), D("600"))

        # Guardrail: overpayment rejected
        over = self.client.post(
            f"/api/jobwork/operations/bills/{bill['id']}/pay/",
            {"amount": "700", "payment_mode": "NEFT"},
            format="json",
            **self.H,
        )
        self.assertEqual(over.status_code, 400)

        # 6. Pay Bill Term 3 (remaining ₹600 = ₹580 bank + ₹20 TDS) -> status becomes paid
        p2_res = self.client.post(
            f"/api/jobwork/operations/bills/{bill['id']}/pay/",
            {
                "amount": "580",
                "tds_amount": "20",
                "term_label": "Term 3 - Final Settlement",
                "payment_mode": "RTGS",
                "payment_reference": "RTGS-FINAL",
            },
            format="json",
            **self.H,
        )
        self.assertEqual(p2_res.status_code, 200, p2_res.content)
        b2 = p2_res.json()
        self.assertEqual(b2["status"], "paid")
        self.assertEqual(D(b2["paid_amount"]), D("1000"))
        self.assertEqual(D(b2["balance_amount"]), D("0"))
        self.assertEqual(b2["payments_count"], 2)

        # 7. Cancel last payment -> bill reverts cleanly to partially_paid (balance ₹600)
        last_pay_id = b2["payments"][0]["id"]
        c_res = self.client.post(
            f"/api/jobwork/operations/payments/{last_pay_id}/cancel/",
            {"reason": "Cheque bounced"},
            format="json",
            **self.H,
        )
        self.assertEqual(c_res.status_code, 200, c_res.content)
        b_after = self.client.get(f"/api/jobwork/operations/bills/{bill['id']}/", **self.H).json()
        self.assertEqual(b_after["status"], "partially_paid")
        self.assertEqual(D(b_after["balance_amount"]), D("600"))

        # 8. Order Accounts & Worker Party Ledger match totals
        acc = self.client.get(f"/api/jobwork/orders/{self.order['id']}/accounts/", **self.H).json()
        self.assertEqual(acc["summary"]["advance_paid"], 300.0)
        self.assertEqual(acc["summary"]["bill_installments_paid"], 400.0)
        self.assertEqual(acc["summary"]["total_paid"], 700.0)
        self.assertEqual(acc["terms"][0]["status"], "paid")
        self.assertEqual(acc["terms"][1]["status"], "paid")

        ledger = self.client.get(f"/api/jobwork/ledger/?worker={self.worker['id']}", **self.H).json()
        self.assertEqual(ledger["totals"]["total_billed"], 1000.0)
        self.assertEqual(ledger["totals"]["total_paid"], 700.0)
        self.assertEqual(ledger["totals"]["outstanding_balance"], 300.0)
        self.assertEqual(len(ledger["entries"]), 3)

    def test_sales_order_one_step_allocation_damaged_missing_and_client_privacy(self):
        # Create Warehouse Manager, In-House Manager, Sales user, and Accounts user
        wh_mgr = User.objects.create_user("wh_mgr", password="x")
        wh_mgr.companies.add(self.company)
        wh_role = Role.objects.create(name="warehouse", company=self.company)
        UserRole.objects.create(user=wh_mgr, role=wh_role)

        inhouse_mgr = User.objects.create_user("inhouse_mgr", password="x")
        inhouse_mgr.companies.add(self.company)
        mgr_role = Role.objects.create(name="jobwork", company=self.company)
        UserRole.objects.create(user=inhouse_mgr, role=mgr_role)

        sales_user = User.objects.create_user("sales_exec", password="x")
        sales_user.companies.add(self.company)
        sales_role = Role.objects.create(name="sales", company=self.company)
        UserRole.objects.create(user=sales_user, role=sales_role)

        accounts_user = User.objects.create_user("acct_exec", password="x")
        accounts_user.companies.add(self.company)
        acct_role = Role.objects.create(name="accounts", company=self.company)
        UserRole.objects.create(user=accounts_user, role=acct_role)

        # 1. Admin checks Sales Order and in ONE step creates Job Work Order + allocates Job Worker + WH & In-House Managers
        self.client.force_authenticate(self.admin)
        so2, line2 = self.make_order(D("100"))
        created = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line2.id,
                "qty_for_job_work": "100",
                "delivery_mode": "full",
                "warehouse_members": [wh_mgr.id],
                "manager_members": [inhouse_mgr.id],
                "initial_worker": self.worker["id"],
                "initial_job_type": self.jtype["id"],
                "initial_rate": "5.00",
            },
        )
        self.assertEqual(created.status_code, 201, created.json())
        order_data = created.json()
        self.assertEqual(order_data["customer_name"], "Acme")
        self.assertEqual(order_data["customer_po_ref"], "PO-77")
        weaving_stage = self.stage(order_data, "WEAVING")
        self.assertEqual(len(weaving_stage["assignments"]), 1)
        assign = weaving_stage["assignments"][0]
        self.assertEqual(D(assign["assigned_qty"]), D("100"))
        self.assertEqual(D(assign["rate"]), D("5.00"))

        # 2. Client Privacy: Warehouse Manager & In-House Manager NEVER see customer_name or Customer/Sales APIs
        for mgr in (wh_mgr, inhouse_mgr):
            self.client.force_authenticate(mgr)
            st = self.client.get("/api/jobwork/status/", **self.H).json()
            self.assertFalse(st["can_view_client_details"])
            od = self.client.get(f"/api/jobwork/orders/{order_data['id']}/", **self.H).json()
            self.assertEqual(od["customer_name"], "")
            self.assertEqual(od["customer_po_ref"], "")
            assigns = self.client.get(f"/api/jobwork/operations/assignments/?order={order_data['id']}", **self.H).json()
            self.assertEqual(assigns[0]["customer_name"], "")
            self.assertEqual(self.client.get("/api/customers/customers/", **self.H).status_code, 403)
            self.assertEqual(self.client.get("/api/customers/customers/minimal/", **self.H).status_code, 403)
            self.assertEqual(self.client.get("/api/sales/sales-orders/", **self.H).status_code, 403)

        # Sales & Accounts CAN view customer & sales endpoints
        for client_user in (sales_user, accounts_user):
            self.client.force_authenticate(client_user)
            self.assertEqual(self.client.get("/api/customers/customers/minimal/", **self.H).status_code, 200)
            self.assertEqual(self.client.get("/api/sales/sales-orders/", **self.H).status_code, 200)

        # 3. Warehouse Manager issues raw materials based on BOM -> Outward DC generated
        self.client.force_authenticate(wh_mgr)
        iss = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": assign["id"],
                "warehouse": self.wh1.id,
                "lines": [
                    {
                        "product": self.raw_product.id,
                        "uom": self.roll_uom.id,
                        "qty": "10",
                        "rolls_issued": "10",
                        "deduction_rate": "0",
                    }
                ],
            },
        )
        self.assertEqual(iss.status_code, 201, iss.json())
        self.assertTrue(iss.json()["issue_number"].startswith("JWI-"))

        # 4. In-House Manager receives out-product: 85 Good + 10 Damaged (₹2/pc = ₹20) + 5 Missing (₹5/pc = ₹25) = 100 accounted
        self.client.force_authenticate(inhouse_mgr)
        rec = self.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": assign["id"],
                "warehouse": self.wh2.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "85",
                "damaged_qty": "10",
                "missing_qty": "5",
                "damage_deduction_rate": "2",
                "missing_deduction_rate": "5",
                "damage_notes": "10 broken sliders, 5 short return",
                "rolls_used": "10",
            },
        )
        self.assertEqual(rec.status_code, 201, rec.json())
        rd = rec.json()
        self.assertEqual(D(rd["good_qty"]), D("85"))
        self.assertEqual(D(rd["damaged_qty"]), D("10"))
        self.assertEqual(D(rd["missing_qty"]), D("5"))
        # Good stock increased ONLY by 85
        self.assertEqual(Stock.objects.get(warehouse=self.wh2, product=self.product).quantity, D("85"))
        # Assignment is now fully received (85 + 10 + 5 = 100)
        a_after = self.client.get(f"/api/jobwork/operations/assignments/?order={order_data['id']}", **self.H).json()[0]
        self.assertEqual(a_after["status"], "received")
        self.assertEqual(D(a_after["pending_qty"]), D("0"))

        # 5. Admin creates Worker Bill -> Gross = 85 × ₹5 = ₹425, Deductions = ₹20 + ₹25 = ₹45, Payable = ₹380
        self.client.force_authenticate(self.admin)
        bill_res = self.post(
            "/api/jobwork/operations/bills/",
            {
                "worker": self.worker["id"],
                "receipt_ids": [rd["id"]],
            },
        )
        self.assertEqual(bill_res.status_code, 201, bill_res.json())
        bd = bill_res.json()
        self.assertEqual(D(bd["gross_amount"]), D("425"))
        self.assertEqual(D(bd["deduction_amount"]), D("45"))
        self.assertEqual(D(bd["payable_amount"]), D("380"))
        self.assertEqual(D(bd["lines"][0]["damaged_qty"]), D("10"))
        self.assertEqual(D(bd["lines"][0]["missing_qty"]), D("5"))

    def test_external_worker_warehouse_payable_breakdown_raise_po_and_admin_direct_pay(self):
        from apps.purchases.models import PurchaseOrder

        mgr = User.objects.create_user("jw_mgr_po", password="x")
        mgr.companies.add(self.company)
        mgr_role = Role.objects.create(name="jobwork", company=self.company)
        UserRole.objects.create(user=mgr, role=mgr_role)

        # Admin creates an External Job Work Order with External Warehouse (with address & phone) + Job Worker + Manager allocated
        self.wh1.warehouse_type = "external"
        self.wh1.location = "Tiruppur Industrial Estate"
        self.wh1.address = "Plot 14, SIDCO Industrial Estate, Tiruppur 641602"
        self.wh1.phone = "9842211223"
        self.wh1.contact_person = "Selvam"
        self.wh1.save(update_fields=["warehouse_type", "location", "address", "phone", "contact_person"])

        self.client.force_authenticate(self.admin)
        so, line = self.make_order(D("200"))
        created = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line.id,
                "job_work_mode": "external",
                "warehouse": self.wh1.id,
                "qty_for_job_work": "200",
                "delivery_mode": "full",
                "manager_members": [mgr.id],
                "initial_worker": self.worker["id"],
                "initial_job_type": self.jtype["id"],
                "initial_rate": "6.00",
            },
        )
        self.assertEqual(created.status_code, 201, created.json())
        order_id = created.json()["id"]

        # 1. Both Admin AND Manager can see External Warehouse (name, address, phone) & Job Worker details on the Order Detail card
        for u, expect_client in ((self.admin, "Acme"), (mgr, "")):
            self.client.force_authenticate(u)
            od = self.client.get(f"/api/jobwork/orders/{order_id}/", **self.H).json()
            self.assertEqual(od["warehouse_name"], self.wh1.name)
            self.assertEqual(od["warehouse_address"], "Plot 14, SIDCO Industrial Estate, Tiruppur 641602")
            self.assertEqual(od["warehouse_phone"], "9842211223")
            self.assertEqual(od["warehouse_contact_person"], "Selvam")
            self.assertEqual(len(od["assigned_workers_detail"]), 1)
            self.assertEqual(od["assigned_workers_detail"][0]["name"], self.worker["name"])
            self.assertEqual(od["assigned_workers_detail"][0]["estimated_cost"], 1200.0)
            self.assertEqual(od["customer_name"], expect_client)

        # 1b. Even BEFORE any worker is assigned, Total Payable is auto-calculated from stage default JobWorkType rates (never ₹0.00)
        self.client.force_authenticate(self.admin)
        so_unassigned, line_unassigned = self.make_order(D("100"))
        unassigned_id = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line_unassigned.id,
                "job_work_mode": "external",
                "warehouse": self.wh1.id,
                "qty_for_job_work": "100",
                "delivery_mode": "full",
            },
        ).json()["id"]
        unassigned_acct = self.client.get(f"/api/jobwork/orders/{unassigned_id}/accounts/", **self.H).json()
        self.assertGreater(unassigned_acct["summary"]["contract_total"], 0)
        self.assertGreater(unassigned_acct["summary"]["balance_payable"], 0)
        self.assertGreater(unassigned_acct["summary"]["suggested_unit_rate"], 0)
        self.assertTrue(any(row["is_estimated_stage"] for row in unassigned_acct["payable_breakdown"]))

        # 2. Order Accounts clearly shows Payable Breakdown (200 * ₹6 = ₹1,200) — never empty
        self.client.force_authenticate(mgr)
        acct = self.client.get(f"/api/jobwork/orders/{order_id}/accounts/", **self.H).json()
        self.assertEqual(acct["summary"]["estimated_value"], 1200.0)
        self.assertEqual(acct["summary"]["contract_total"], 1200.0)
        self.assertEqual(acct["summary"]["balance_payable"], 1200.0)
        self.assertEqual(len(acct["payable_breakdown"]), 1)
        self.assertEqual(acct["payable_breakdown"][0]["worker_name"], self.worker["name"])

        # 3. Manager raises a Draft PO following the standard Purchases PO flow
        po_res = self.post(
            f"/api/jobwork/orders/{order_id}/raise-po/",
            {"quantity": "200", "rate": "6.00", "remarks": "External unit PO"},
        )
        self.assertEqual(po_res.status_code, 201, po_res.json())
        po_data = po_res.json()["purchase_order"]
        self.assertEqual(po_data["status"], "draft")
        self.assertEqual(po_data["grand_total"], 1200.0)
        self.assertEqual(len(po_res.json()["purchase_orders"]), 1)
        self.assertTrue(
            PurchaseOrder.objects.filter(
                pk=po_data["id"], source="job_work", source_job_work_order_id=order_id, status="draft"
            ).exists()
        )

        # 4. Manager CANNOT use Admin Direct Pay (403)
        denied = self.post(
            f"/api/jobwork/orders/{order_id}/direct-pay/",
            {"amount": "1200", "payment_mode": "NEFT"},
        )
        self.assertEqual(denied.status_code, 403)

        # 5. Admin Direct Pay auto-approves the Draft PO and records payment in one step
        self.client.force_authenticate(self.admin)
        dp_res = self.post(
            f"/api/jobwork/orders/{order_id}/direct-pay/",
            {"amount": "1200", "payment_mode": "NEFT", "payment_reference": "UTR-9988"},
        )
        self.assertEqual(dp_res.status_code, 201, dp_res.json())
        dp_body = dp_res.json()
        self.assertEqual(dp_body["purchase_order"]["status"], "approved")
        self.assertEqual(dp_body["summary"]["total_paid"], 1200.0)
        self.assertEqual(dp_body["summary"]["balance_payable"], 0.0)

        # 6. Admin Direct Pay on a fresh order with NO existing PO auto-generates an Approved PO + records payment
        so2, line2 = self.make_order(D("50"))
        order2_id = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line2.id,
                "job_work_mode": "external",
                "warehouse": self.wh1.id,
                "qty_for_job_work": "50",
                "delivery_mode": "full",
                "initial_worker": self.worker["id"],
                "initial_job_type": self.jtype["id"],
                "initial_rate": "10.00",
            },
        ).json()["id"]
        dp2 = self.post(
            f"/api/jobwork/orders/{order2_id}/direct-pay/",
            {"amount": "500", "payment_mode": "UPI", "payment_reference": "UPI-77"},
        )
        self.assertEqual(dp2.status_code, 201, dp2.json())
        self.assertTrue(dp2.json()["po_auto_created"])
        self.assertEqual(dp2.json()["purchase_order"]["status"], "approved")
        self.assertEqual(dp2.json()["purchase_order"]["grand_total"], 500.0)
        self.assertEqual(dp2.json()["summary"]["total_paid"], 500.0)
        self.assertEqual(dp2.json()["summary"]["balance_payable"], 0.0)

    def test_prepare_external_internal_payment_block_highlight_and_deferred_issue(self):
        from apps.inventory.models import Stock
        from apps.jobwork.models import JobWorker

        self.wh1.warehouse_type = "external"
        self.wh1.name = "A1 Workshop"
        self.wh1.phone = "9998887776"
        self.wh1.save(update_fields=["warehouse_type", "name", "phone"])

        self.client.force_authenticate(self.admin)
        so, line = self.make_order(D("100"))
        order_res = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line.id,
                "job_work_mode": "external",
                "warehouse": self.wh1.id,
                "qty_for_job_work": "100",
                "delivery_mode": "full",
            },
        )
        self.assertEqual(order_res.status_code, 201, order_res.json())
        order_data = order_res.json()
        order_id = order_data["id"]
        stage_id = order_data["stages"][0]["id"]

        # 1. prepare-external auto-assigns an active JobWorker to the stage
        prep = self.post(f"/api/jobwork/stages/{stage_id}/prepare-external/", {})
        self.assertEqual(prep.status_code, 200, prep.json())
        assign_id = prep.json()["assignment_id"]
        self.assertTrue(assign_id)
        self.assertEqual(prep.json()["stages"][0]["assignments"][0]["worker"], self.worker["id"])

        # 2. Deferred inventory issue from user's own (internal) warehouse holds stock deduction
        self.wh2.warehouse_type = "internal"
        self.wh2.save(update_fields=["warehouse_type"])
        stock_before = Stock.objects.filter(
            company=self.company, warehouse=self.wh2, product=self.raw_product, uom=self.uom
        ).first()
        qty_before = stock_before.quantity if stock_before else D("0")
        issue_res = self.post(
            "/api/jobwork/operations/issues/",
            {
                "assignment": assign_id,
                "warehouse": self.wh2.id,
                "defer_inventory_update": True,
                "lines": [{"product": self.raw_product.id, "uom": self.uom.id, "qty": "25"}],
            },
        )
        self.assertEqual(issue_res.status_code, 201, issue_res.json())
        self.assertTrue(issue_res.json()["defer_inventory_update"])
        stock_after = Stock.objects.filter(
            company=self.company, warehouse=self.wh2, product=self.raw_product, uom=self.uom
        ).first()
        self.assertEqual(stock_after.quantity if stock_after else D("0"), qty_before)

        # 3. Admin can highlight / unhighlight ongoing job works
        hl = self.post(
            f"/api/jobwork/orders/{order_id}/toggle-highlight/",
            {"is_highlighted": True, "highlight_note": "Priority after in-house work"},
        )
        self.assertEqual(hl.status_code, 200, hl.json())
        self.assertTrue(hl.json()["is_highlighted"])
        self.assertEqual(hl.json()["highlight_note"], "Priority after in-house work")

        # 4. Internal Job Work rejects Raise PO & Direct Pay
        so_int, line_int = self.make_order(D("50"))
        int_order = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line_int.id,
                "job_work_mode": "internal",
                "warehouse": self.wh2.id,
                "qty_for_job_work": "50",
                "delivery_mode": "full",
            },
        )
        self.assertEqual(int_order.status_code, 201, int_order.json())
        int_id = int_order.json()["id"]
        po_int = self.post(f"/api/jobwork/orders/{int_id}/raise-po/", {"quantity": "50", "rate": "5"})
        self.assertEqual(po_int.status_code, 400)
        dp_int = self.post(f"/api/jobwork/orders/{int_id}/direct-pay/", {"amount": "250"})
        self.assertEqual(dp_int.status_code, 400)

    def test_split_receive_dc_with_damage_report_and_photo_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_authenticate(self.admin)
        so, line = self.make_order(D("100"))
        order_res = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line.id,
                "job_work_mode": "external",
                "qty_for_job_work": "100",
                "delivery_mode": "full",
            },
        )
        self.assertEqual(order_res.status_code, 201, order_res.json())
        stage_id = order_res.json()["stages"][0]["id"]
        assign_id = self.post(f"/api/jobwork/stages/{stage_id}/prepare-external/", {}).json()["assignment_id"]

        # Split #1: receive 40 good + 5 damaged with damage_report + photo upload (multipart)
        photo = SimpleUploadedFile("damage1.jpg", b"\xff\xd8\xff\xe0test-jpeg", content_type="image/jpeg")
        r1 = self.client.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": assign_id,
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "40",
                "damaged_qty": "5",
                "damage_notes": "Broken sliders",
                "damage_report": "5 pieces had bent slider teeth in split batch 1",
                "damage_photo": photo,
            },
            format="multipart",
            **self.H,
        )
        self.assertEqual(r1.status_code, 201, r1.json())
        d1 = r1.json()
        self.assertEqual(d1["split_number"], 1)
        self.assertEqual(d1["damage_report"], "5 pieces had bent slider teeth in split batch 1")
        self.assertTrue(d1["damage_photo_url"])

        # Split #2: receive remaining 55 good
        r2 = self.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": assign_id,
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "55",
            },
        )
        self.assertEqual(r2.status_code, 201, r2.json())
        self.assertEqual(r2.json()["split_number"], 2)

    def test_split_batch_unlocks_next_stage_in_parallel(self):
        self.client.force_authenticate(self.admin)
        so, line = self.make_order(D("1000"))
        order_res = self.post(
            "/api/jobwork/orders/",
            {
                "sales_order_item": line.id,
                "job_work_mode": "external",
                "qty_for_job_work": "1000",
                "delivery_mode": "full",
            },
        )
        self.assertEqual(order_res.status_code, 201, order_res.json())
        order_data = order_res.json()
        order_id = order_data["id"]
        stage1 = order_data["stages"][0]
        stage2 = order_data["stages"][1]
        self.assertEqual(stage1["status"], "ready")
        self.assertEqual(stage2["status"], "locked")

        # Start Stage 1 and receive a split batch of 100 PCS (900 PCS still remaining in Stage 1)
        assign1_id = self.post(f"/api/jobwork/stages/{stage1['id']}/prepare-external/", {}).json()["assignment_id"]
        rec1 = self.post(
            "/api/jobwork/operations/receipts/",
            {
                "assignment": assign1_id,
                "warehouse": self.wh1.id,
                "output_product": self.product.id,
                "uom": self.uom.id,
                "good_qty": "100",
            },
        )
        self.assertEqual(rec1.status_code, 201, rec1.json())

        # Stage 2 should IMMEDIATELY unlock to 'ready' with 100 PCS available from Stage 1
        refreshed = self.client.get(f"/api/jobwork/orders/{order_id}/", **self.H).json()
        s1 = refreshed["stages"][0]
        s2 = refreshed["stages"][1]
        self.assertEqual(s1["status"], "in_progress")
        self.assertEqual(s2["status"], "ready")
        self.assertEqual(s2["available_from_prev_stage"], 100.0)
        self.assertEqual(s2["ready_to_start_qty"], 100.0)

        # User can immediately start Stage 2 for those 100 PCS
        prep2 = self.post(f"/api/jobwork/stages/{stage2['id']}/prepare-external/", {"qty": "100"})
        self.assertEqual(prep2.status_code, 200, prep2.json())
        s2_after = prep2.json()["stages"][1]
        self.assertEqual(s2_after["status"], "in_progress")
        self.assertEqual(float(s2_after["assigned_total"]), 100.0)
        self.assertEqual(s2_after["ready_to_start_qty"], 0.0)

        # Trying to start more on Stage 2 before Stage 1 receives another split is blocked
        over = self.post(f"/api/jobwork/stages/{stage2['id']}/prepare-external/", {"qty": "50"})
        self.assertEqual(over.status_code, 400)



