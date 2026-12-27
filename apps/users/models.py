from django.contrib.auth.models import AbstractUser
from django.db import models
from apps.core.models import BaseModel
from apps.companies.models import Company

class Permission(BaseModel):
    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=150)
    # Module grouping (important for UI)
    module = models.CharField(
        max_length=100,
        help_text="Module name (e.g. users, orders, dashboard)"
    )
    # Action type (view, create, edit, delete, approve, etc.)
    action = models.CharField(
        max_length=50,
        help_text="Action (view, create, edit, delete, approve)"
    )

    # Optional grouping (for UI sections)
    group = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Optional grouping (e.g. User Management)"
    )

    # Description (for admin clarity)
    description = models.TextField(
        blank=True,
        null=True
    )

    # Ordering
    order = models.PositiveIntegerField(default=0)

    # System flag (prevent deletion)
    is_system = models.BooleanField(
        default=False,
        help_text="System permissions cannot be deleted"
    )

    def __str__(self):
        return self.code

class Role(BaseModel):
    name = models.CharField(max_length=120)
    display_name = models.CharField(max_length=100, blank=True)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="roles"
    )
    permissions = models.ManyToManyField(Permission, related_name="roles", blank=True)

    class Meta:
        unique_together = ("name", "company")

    def __str__(self):
        return f"{self.name} ({self.company})"

class User(AbstractUser, BaseModel):
    companies = models.ManyToManyField(
        Company,
        through="UserCompany",
        through_fields=("user", "company"),
        related_name="users"
    )
    roles = models.ManyToManyField(
        "Role",
        through="UserRole",
        through_fields=("user", "role"),
        related_name="users"
    )
    custom_permissions = models.ManyToManyField(
        "Permission",
        through="UserPermission",
        through_fields=("user", "permission"),
        related_name="users"
    )

    def has_permission(self, code, company):
        """Check permission for a specific company"""
        if self.is_superuser:
            return True

        # Custom permissions for the company
        if self.custom_permissions.filter(code=code, userpermission__company=company).exists():
            return True

        # Role-based permissions for the company
        if self.roles.filter(company=company, permissions__code=code).exists():
            return True

        return False

    def get_all_permissions(self, company):
        """Get all permission codes for the user in a company"""
        role_permissions = Permission.objects.filter(
            roles__users=self,
            roles__company=company
        )
        custom_perms = self.custom_permissions.filter(userpermission__company=company)
        combined = set(p.code for p in role_permissions | custom_perms)

        # Auto-surface Job Work module for Warehouse / Manager users allocated to any order
        try:
            from apps.jobwork.permissions import (
                PERM_ORDER_EDIT,
                PERM_STAGE_CONFIRM,
                PERM_VIEW,
                get_user_allocation_roles,
            )

            alloc = get_user_allocation_roles(self, company)
            if alloc["is_allocated"]:
                combined.add(PERM_VIEW)
                combined.add(PERM_ORDER_EDIT)
            if alloc["is_manager_member"]:
                combined.add(PERM_STAGE_CONFIRM)
        except Exception:
            pass

        return combined

# Through tables

class UserCompany(BaseModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    is_owner = models.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "company")

class UserRole(BaseModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    role = models.ForeignKey(Role, on_delete=models.CASCADE)

    class Meta:
        unique_together = ("user", "role")

class UserPermission(BaseModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE)
    company = models.ForeignKey(Company, on_delete=models.CASCADE)

    class Meta:
        unique_together = ("user", "permission", "company")