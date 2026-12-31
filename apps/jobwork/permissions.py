from rest_framework.permissions import BasePermission

# ── Permission codes (the super admin gives these to roles / users) ──────────
PERM_VIEW = "jobwork.view"                    # see masters, orders, stock check
PERM_MASTER_CREATE = "jobwork.create"         # add masters
PERM_MASTER_EDIT = "jobwork.edit"             # edit masters
PERM_MASTER_DELETE = "jobwork.delete"         # delete masters
PERM_ORDER_CREATE = "jobwork.order.create"    # create a job work order
PERM_ORDER_EDIT = "jobwork.order.edit"        # edit / cancel order, edit / skip stages
PERM_STAGE_CONFIRM = "jobwork.stage.confirm"  # confirm a stage as finished (or reopen it)
PERM_RESERVATION = "jobwork.reservation.manage"  # release raw material reservations

ALL_PERMISSIONS = [
    (PERM_VIEW, "Can View Job Work", "view"),
    (PERM_MASTER_CREATE, "Can Create Job Work Masters", "create"),
    (PERM_MASTER_EDIT, "Can Edit Job Work Masters", "edit"),
    (PERM_MASTER_DELETE, "Can Delete Job Work Masters", "delete"),
    (PERM_ORDER_CREATE, "Can Create Job Work Order", "create"),
    (PERM_ORDER_EDIT, "Can Edit / Cancel Job Work Order and Stages", "edit"),
    (PERM_STAGE_CONFIRM, "Can Confirm Job Work Stage Finished", "confirm"),
    (PERM_RESERVATION, "Can Release Raw Material Reservation", "manage"),
]

MASTER_PERMISSION_MAP = {
    "list": PERM_VIEW,
    "retrieve": PERM_VIEW,
    "current": PERM_VIEW,
    "create": PERM_MASTER_CREATE,
    "update": PERM_MASTER_EDIT,
    "partial_update": PERM_MASTER_EDIT,
    "destroy": PERM_MASTER_DELETE,
}


def is_company_admin(user, company):
    """
    Same idea as the frontend: a super user, or a user who has a role
    named "admin" in this company, is allowed to do everything in Job Work.
    """
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    if company is None:
        return False
    return user.roles.filter(company=company, name__iexact="admin").exists()


def get_user_allocation_roles(user, company):
    """
    Returns whether a logged-in user has been allocated by Admin to any active
    JobWorkOrder in `company`, and in which role(s) (warehouse vs manager).
    """
    if not (user and user.is_authenticated) or company is None:
        return {
            "is_warehouse_member": False,
            "is_manager_member": False,
            "is_allocated": False,
            "allocated_order_count": 0,
        }
    from django.db.models import Q
    from .models import JobWorkOrder

    base_qs = JobWorkOrder.objects.filter(company=company, is_deleted=False)
    is_wh = base_qs.filter(warehouse_members=user).exists()
    is_mgr = base_qs.filter(manager_members=user).exists()
    allocated_count = (
        base_qs.filter(
            Q(assigned_members=user) | Q(warehouse_members=user) | Q(manager_members=user)
        )
        .distinct()
        .count()
    )
    return {
        "is_warehouse_member": is_wh,
        "is_manager_member": is_mgr,
        "is_allocated": allocated_count > 0,
        "allocated_order_count": allocated_count,
    }


from apps.core.client_access import can_view_client_details  # noqa: F401


def has_accounts_access(user, company):
    """Returns True if the user has Accounts module permissions in this company."""
    if not (user and user.is_authenticated) or company is None:
        return False
    return bool(
        user.has_permission("accounts.view", company)
        or user.has_permission("accounts.payment.view", company)
    )


def can_receive_jobwork_output(user, company, order):
    """
    Out-product receipt & damaged/missing verification may be performed ONLY by:
      - Admin / Superadmin
      - Allocated In-House Manager (`manager_members`) or Warehouse Manager (`warehouse_members`)
        assigned by Admin to follow up this Job Work Order
      - Users explicitly granted `jobwork.stage.confirm`
    """
    if is_company_admin(user, company):
        return True
    if company is None or order is None or not (user and user.is_authenticated):
        return False
    if order.manager_members.filter(pk=user.pk).exists() or order.warehouse_members.filter(pk=user.pk).exists():
        return True
    if user.has_permission(PERM_STAGE_CONFIRM, company):
        return True
    return False


def has_jobwork_permission(user, company, code):
    if is_company_admin(user, company):
        return True
    if company is None:
        return False
    if bool(user.has_permission(code, company)):
        return True

    # Accounts users can view Job Work orders/bills/ledger and manage payment terms & bill payments
    if code == PERM_VIEW and has_accounts_access(user, company):
        return True
    if code in (PERM_ORDER_EDIT, PERM_STAGE_CONFIRM) and bool(
        user.has_permission("accounts.payment.view", company)
    ):
        return True

    # If Admin explicitly allocated this user (Warehouse / Manager) to one or more
    # Job Work Orders in this company, automatically allow viewing and updating
    # their allocated orders & operations (queryset scoping still enforces strict isolation).
    if code in (PERM_VIEW, PERM_ORDER_EDIT, PERM_STAGE_CONFIRM):
        alloc = get_user_allocation_roles(user, company)
        if alloc["is_allocated"] and code in (PERM_VIEW, PERM_ORDER_EDIT):
            return True
        if alloc["is_manager_member"] and code == PERM_STAGE_CONFIRM:
            return True
    return False


class JobWorkPermission(BasePermission):
    """
    Each view declares `permission_map = {action_name: permission_code}`.
    An action that is not in the map is refused (fail closed).
    Super users always pass.  Everyone else needs the code in a role or
    custom permission for the current company.
    """

    message = "You do not have permission to do this job work action."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False

        action = getattr(view, "action", None)
        if action == "metadata" or request.method == "OPTIONS":
            return True

        mapping = getattr(view, "permission_map", {})
        if action is None:
            method_key = request.method.lower()
            code = mapping.get(method_key, mapping.get("*"))
        else:
            code = mapping.get(action, mapping.get("*"))
        if not code:
            return False

        company = getattr(request, "company", None)
        if company is None:
            self.message = "Company not specified. Please select a company and try again."
            return False

        if not user.is_superuser and not user.companies.filter(pk=company.pk).exists():
            self.message = "You do not have access to the selected company."
            return False

        if has_jobwork_permission(user, company, code):
            return True

        self.message = f"You do not have the '{code}' permission. Ask the super admin to give it to your role."
        return False
