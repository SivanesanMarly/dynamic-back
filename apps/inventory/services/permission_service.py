# inventory/services/permission_service.py
from apps.inventory.models import EmployeeDepartmentAccess, Department


class DepartmentPermissionService:

    @staticmethod
    def get_accessible_departments(user, company, permission="can_view"):
        """
        Returns a queryset of Department IDs accessible to the user.
        Superusers and company owners see everything.
        """
        if user.is_superuser:
            return Department.objects.filter(company=company)

        filter_kwargs = {
            "user": user,
            "company": company,
            permission: True,
        }
        dept_ids = (
            EmployeeDepartmentAccess.objects
            .filter(**filter_kwargs)
            .values_list("department_id", flat=True)
        )
        return Department.objects.filter(pk__in=dept_ids, company=company)

    @staticmethod
    def has_department_permission(user, department, permission="can_view"):
        """Returns True if user has the specified permission for the given department."""
        if user.is_superuser:
            return True
        return EmployeeDepartmentAccess.objects.filter(
            user=user, department=department, **{permission: True}
        ).exists()

    @staticmethod
    def assert_department_permission(user, department, permission="can_view"):
        """Raises PermissionDenied if user lacks the given permission."""
        from rest_framework.exceptions import PermissionDenied
        if not DepartmentPermissionService.has_department_permission(user, department, permission):
            raise PermissionDenied(
                f"You do not have '{permission}' access to department '{department}'."
            )

    @staticmethod
    def filter_queryset_by_dept_access(user, company, queryset, dept_field="department", permission="can_view"):
        """
        Filters any queryset to rows whose department field the user can access.
        Pass dept_field='department__id' for nested lookups.
        """
        if user.is_superuser:
            return queryset
        accessible_ids = (
            EmployeeDepartmentAccess.objects
            .filter(user=user, company=company, **{permission: True})
            .values_list("department_id", flat=True)
        )
        return queryset.filter(**{f"{dept_field}__in": accessible_ids})
