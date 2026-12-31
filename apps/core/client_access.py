"""
Centralized Client / Customer Privacy Access Control.

Business rule:
- Client / Customer names, PO references, and customer/sales records MUST NOT be
  visible to Warehouse Managers, Production Managers, Job Work Managers, or other
  operational staff.
- ONLY Admin / Superadmin, Sales, and Accounts roles may view or manage client details.
"""
from rest_framework.exceptions import PermissionDenied

CLIENT_ALLOWED_ROLE_PREFIXES = ("admin", "superadmin", "super_admin", "sales", "account", "finance")
CLIENT_ALLOWED_PERMISSIONS = (
    "customers.view",
    "sales.view",
    "accounts.view",
    "accounts.payment.view",
)


def can_view_client_details(user, company) -> bool:
    """
    Returns True ONLY for Superadmin, Company Admin / Owner, Sales, or Accounts users.
    Returns False for Warehouse Managers, Job Work Managers, Production Managers, etc.
    """
    if not (user and getattr(user, "is_authenticated", False)):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if company is None:
        return False

    # Company owner is always treated as admin
    try:
        from apps.users.models import UserCompany

        if UserCompany.objects.filter(user=user, company=company, is_owner=True).exists():
            return True
    except Exception:
        pass

    # Check company roles: allow Admin, Sales, Accounts / Finance only
    role_names = list(user.roles.filter(company=company).values_list("name", flat=True))
    for rname in role_names:
        norm = (rname or "").strip().lower()
        if any(norm == p or norm.startswith(p) for p in CLIENT_ALLOWED_ROLE_PREFIXES):
            return True

    # Check explicit Sales / Accounts / Customer permissions
    for perm_code in CLIENT_ALLOWED_PERMISSIONS:
        try:
            if user.has_permission(perm_code, company):
                return True
        except Exception:
            pass

    return False


def require_client_details_access(request, company=None):
    """Raise HTTP 403 PermissionDenied if the requester is not Admin, Sales, or Accounts."""
    comp = company if company is not None else getattr(request, "company", None)
    if not can_view_client_details(getattr(request, "user", None), comp):
        raise PermissionDenied(
            "Client / customer details are restricted to Admin, Sales, and Accounts roles only."
        )
