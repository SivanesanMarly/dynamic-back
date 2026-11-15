# inventory/permissions.py
from rest_framework.permissions import BasePermission
from apps.inventory.services.permission_service import DepartmentPermissionService


class CanViewDepartment(BasePermission):
    message = "You do not have view access to this department."

    def has_object_permission(self, request, view, obj):
        dept = getattr(obj, "department", obj)
        return DepartmentPermissionService.has_department_permission(
            request.user, dept, "can_view"
        )


class CanCreateInDepartment(BasePermission):
    message = "You do not have create access to this department."

    def has_object_permission(self, request, view, obj):
        dept = getattr(obj, "department", obj)
        return DepartmentPermissionService.has_department_permission(
            request.user, dept, "can_create"
        )


class CanEditInDepartment(BasePermission):
    message = "You do not have edit access to this department."

    def has_object_permission(self, request, view, obj):
        dept = getattr(obj, "department", obj)
        return DepartmentPermissionService.has_department_permission(
            request.user, dept, "can_edit"
        )


class CanReportDepartment(BasePermission):
    message = "You do not have report access to this department."

    def has_object_permission(self, request, view, obj):
        dept = getattr(obj, "department", obj)
        return DepartmentPermissionService.has_department_permission(
            request.user, dept, "can_report"
        )


class IsWarehouseManager(BasePermission):
    """Allows access only to superusers (warehouse-level management)."""
    message = "Warehouse management requires admin privileges."

    def has_permission(self, request, view):
        return request.user and request.user.is_superuser
