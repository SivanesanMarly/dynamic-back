"""Seed standard ERP access roles and optional role-specific starter users.

The command is idempotent: it never deletes records, never changes an
existing user's password and never removes an existing role assignment.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.companies.models import Company
from apps.users.models import Permission, Role, User, UserCompany, UserRole


ROLE_DEFINITIONS = {
    "admin": ("Administrator", None),
    "sales": ("Sales & Customer Service", {"dashboard.view", "products.view", "customers.view"}),
    "purchase": (
        "Purchase Manager",
        {"dashboard.view", "products.view", "suppliers.view", "suppliers.create", "suppliers.edit",
         "purchases.view", "purchases.create", "purchases.edit", "purchases.approve", "purchases.send_email",
         "goods-receipts.view", "goods-receipts.create", "goods-receipts.edit", "goods-receipts.approve"},
    ),
    "warehouse": (
        "Warehouse & Inventory",
        {"dashboard.view", "products.view", "goods-receipts.view", "goods-receipts.create", "goods-receipts.edit",
         "purchases.stock-received.view", "jobwork.view"},
    ),
    "production": ("Production", {"dashboard.view", "products.view", "jobwork.view", "jobwork.order.create"}),
    "jobwork": (
        "Job Work Manager",
        {"dashboard.view", "products.view", "jobwork.view", "jobwork.create", "jobwork.edit", "jobwork.delete",
         "jobwork.order.create", "jobwork.order.edit", "jobwork.reservation.manage", "jobwork.stage.confirm"},
    ),
    "accounts": (
        "Accounts",
        {"dashboard.view", "customers.view", "purchase-invoices.view", "purchase-invoices.verify",
         "purchase-invoices.payment-approval", "accounts.aging-report.view", "accounts.due-bills-report.view",
         "accounts.payment-report.view", "accounts.payment.view", "accounts.record-payment",
         "accounts.supplier-outstanding.view"},
    ),
    "viewer": ("Read-only Viewer", {"dashboard.view", "products.view", "suppliers.view", "purchases.view", "jobwork.view"}),
}

DEMO_USERS = {
    "sales": ("Sales", "User"),
    "warehouse": ("Warehouse", "User"),
    "production": ("Production", "User"),
    "jobwork": ("Job Work", "User"),
    "accounts": ("Accounts", "User"),
    "viewer": ("Viewer", "User"),
}


class Command(BaseCommand):
    help = "Create standard ERP roles for each active company; optionally add starter users."

    def add_arguments(self, parser):
        parser.add_argument("--company", help="Seed only this company ID. Defaults to every active company.")
        parser.add_argument("--with-starter-users", action="store_true", help="Create role-specific starter accounts.")
        parser.add_argument("--password", help="Required with --with-starter-users. Used only for newly created users.")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["with_starter_users"] and not options["password"]:
            raise CommandError("Use --password with --with-starter-users; existing passwords are never changed.")

        companies = Company.objects.filter(is_active=True, is_deleted=False)
        if options["company"]:
            companies = companies.filter(pk=options["company"])
        if not companies.exists():
            raise CommandError("No matching active company found.")

        all_permissions = list(Permission.objects.filter(is_active=True))
        by_code = {p.code: p for p in all_permissions}
        made_roles = made_users = assignments = 0

        for company in companies:
            role_by_name = {}
            for name, (display_name, codes) in ROLE_DEFINITIONS.items():
                # Include soft-deleted rows: the normal manager hides them,
                # while the DB's unique index still prevents a duplicate.
                role = Role.all_objects.filter(company=company, name=name).first()
                created = role is None
                if created:
                    role = Role.objects.create(company=company, name=name, display_name=display_name)
                elif role.is_deleted or not role.is_active:
                    role.is_deleted = False
                    role.is_active = True
                    role.deleted_at = None
                    role.deleted_by = None
                    role.save(update_fields=["is_deleted", "is_active", "deleted_at", "deleted_by"])
                if not role.display_name:
                    role.display_name = display_name
                    role.save(update_fields=["display_name"])
                role_by_name[name] = role
                made_roles += int(created)
                # Admin intentionally receives every current and future seeded permission.
                permissions = all_permissions if codes is None else [by_code[c] for c in codes if c in by_code]
                role.permissions.add(*permissions)

            if options["with_starter_users"]:
                prefix = company.company_prefix or f"company{company.id}"
                prefix = prefix.lower().replace(" ", "")
                for role_name, (first_name, last_name) in DEMO_USERS.items():
                    username = f"{prefix}.{role_name}"
                    email = f"{username}@example.invalid"
                    user, created = User.objects.get_or_create(
                        username=username,
                        defaults={"email": email, "first_name": first_name, "last_name": last_name, "is_active": True},
                    )
                    if created:
                        user.set_password(options["password"])
                        user.save(update_fields=["password"])
                        made_users += 1
                    _, member_created = UserCompany.objects.get_or_create(user=user, company=company)
                    _, role_created = UserRole.objects.get_or_create(user=user, role=role_by_name[role_name])
                    assignments += int(member_created) + int(role_created)

        self.stdout.write(self.style.SUCCESS(
            f"ERP access seeded: {made_roles} role(s), {made_users} starter user(s), {assignments} membership/role assignment(s)."
        ))
