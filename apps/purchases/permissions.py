from rest_framework.permissions import BasePermission


class CanApproveGRN(BasePermission):
    """
    Allows only users with the `purchases.approve_grn` permission
    to confirm or cancel a Goods Receipt Note.
    """

    message = "You do not have permission to approve or cancel this GRN."

    def has_object_permission(self, request, view, obj):
        # Restrict only confirm & cancel actions
        if view.action in ["confirm", "cancel"]:
            return request.user.has_perm("goods-receipts.approve")

        return True
