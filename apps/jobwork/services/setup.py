"""
One-click / one-command setup of Job Work for a company:
  * the permission rows (global)
  * the 4 default categories (only when the company has none)
  * grants every job work permission to roles named "admin"
"""
from apps.users.models import Permission, Role

from ..models import JobWorkCategory
from ..permissions import ALL_PERMISSIONS

DEFAULT_CATEGORIES = [
    (1, "WEAVING", "Weaving"),
    (2, "DYEING", "Dyeing"),
    (3, "PAINT_PRINT", "Painting & Printing"),
    (4, "CUT_ASSEMBLY", "Cutting & Assembly"),
]


def ensure_permissions():
    """Create missing permission rows. Returns the list of codes created."""
    created = []
    for order, (code, name, action) in enumerate(ALL_PERMISSIONS):
        _, was_created = Permission.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "module": "Job Work",
                "action": action,
                "group": "Job Work Management",
                "order": order,
            },
        )
        if was_created:
            created.append(code)
    return created


def ensure_default_categories(company):
    """Create the 4 default categories only if the company has none yet."""
    if JobWorkCategory.all_objects.filter(company=company).exists():
        return []
    made = []
    for seq, code, name in DEFAULT_CATEGORIES:
        JobWorkCategory.all_objects.get_or_create(
            company=company, code=code, defaults={"name": name, "sequence": seq}
        )
        made.append(name)
    return made


def grant_to_admin_roles(company):
    """Give all job work permissions to every role named 'admin' of the company."""
    perms = list(Permission.objects.filter(code__in=[c for c, _, _ in ALL_PERMISSIONS]))
    count = 0
    for role in Role.objects.filter(company=company, name__iexact="admin"):
        role.permissions.add(*perms)
        count += 1
    return count


def run_setup(company):
    return {
        "permissions_created": ensure_permissions(),
        "categories_created": ensure_default_categories(company),
        "admin_roles_updated": grant_to_admin_roles(company),
    }
