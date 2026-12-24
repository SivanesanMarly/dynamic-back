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


def has_jobwork_permission(user, company, code):
    if is_company_admin(user, company):
        return True
    if company is None:
        return False
    return bool(user.has_permission(code, company))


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
