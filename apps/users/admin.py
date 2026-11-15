from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.db import connection, router
from django.db.utils import ProgrammingError, OperationalError
from .models import User, Role, Permission, UserCompany, UserRole, UserPermission
from apps.companies.models import Company
from apps.core.admin import ForceDeleteCollector, soft_delete_selected, restore_selected


def _table_exists(table_name):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table_name],
        )
        return cursor.fetchone()[0] > 0


def _cleanup_before_user_delete(user_pks):
    """
    Pre-delete rows in FK tables that block user deletion.

    Two categories:
    - Orphan tables (employee app not in INSTALLED_APPS): Django's Collector
      never touches them, DB RESTRICT blocks the DELETE.
    - Django-managed tables (authtoken_token): Collector would handle them,
      but the table may be absent from the DB despite migrations being recorded
      as applied. Pre-deleting here prevents a ProgrammingError 1146.
    """
    if not user_pks:
        return
    placeholders = ','.join(['%s'] * len(user_pks))
    pk_list = list(user_pks)

    with connection.cursor() as cursor:
        # --- orphan: employee_department_access ---
        if _table_exists("employee_department_access"):
            cursor.execute(
                f"DELETE FROM employee_department_access "
                f"WHERE user_id IN ({placeholders})",
                pk_list,
            )
            cursor.execute(
                f"UPDATE employee_department_access "
                f"SET granted_by_id = NULL "
                f"WHERE granted_by_id IN ({placeholders})",
                pk_list,
            )

        # --- authtoken_token (may be missing if DB diverged from migration state) ---
        if _table_exists("authtoken_token"):
            cursor.execute(
                f"DELETE FROM authtoken_token WHERE user_id IN ({placeholders})",
                pk_list,
            )


def force_delete_users(modeladmin, request, queryset):
    user_pks = list(queryset.values_list('pk', flat=True))
    if not user_pks:
        return
    _cleanup_before_user_delete(user_pks)
    model = queryset.model
    using = router.db_for_write(model)
    objs = list(model._default_manager.using(using).filter(pk__in=user_pks))
    collector = ForceDeleteCollector(using=using)
    collector.collect_force(objs)
    total, _ = collector.delete()
    modeladmin.message_user(
        request,
        f"Force deleted {total} record(s).",
        messages.WARNING,
    )

force_delete_users.short_description = "Force delete selected users (permanent)"


# -------------------
# Permission Admin
# -------------------
@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'module', 'action', 'group')
    list_filter = ('module', 'action', 'group')
    search_fields = ('code', 'name', 'module', 'action', 'group', 'description')
    ordering = ('module', 'action')


# -------------------
# Role Admin
# -------------------
@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "company"]
    list_filter = ["company"]
    search_fields = ["name"]
    filter_horizontal = ["permissions"]


# -------------------
# Inline Admins for through tables
# -------------------
class UserCompanyInline(admin.TabularInline):
    model = UserCompany
    fk_name = "user"
    extra = 1

class UserRoleInline(admin.TabularInline):
    model = UserRole
    fk_name = "user"
    extra = 1

class UserPermissionInline(admin.TabularInline):
    model = UserPermission
    fk_name = "user"
    extra = 1


# -------------------
# User Admin
# -------------------
@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ["id", "username", "email", "is_superuser", "is_deleted"]
    list_filter = ["is_superuser", "is_deleted"]
    search_fields = ["username", "email"]
    actions = [soft_delete_selected, restore_selected, force_delete_users]

    inlines = [UserCompanyInline, UserRoleInline, UserPermissionInline]

    def get_queryset(self, request):
        return User.all_objects.all()

    def get_deleted_objects(self, objs, request):
        """
        Override so a missing authtoken_token (or other absent table) doesn't
        crash the confirmation page.  The actual pre-deletion cleanup in
        delete_queryset / delete_model handles those rows.
        """
        try:
            return super().get_deleted_objects(objs, request)
        except (ProgrammingError, OperationalError) as exc:
            if "doesn't exist" in str(exc) or "1146" in str(exc):
                # Fallback: just list the user objects; related detail unavailable
                return (
                    [str(o) for o in objs],
                    {User._meta.verbose_name: len(objs)},
                    set(),
                    [],
                )
            raise

    def delete_model(self, request, obj):
        """Single-object delete from the change page."""
        _cleanup_before_user_delete([obj.pk])
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        """Bulk 'Delete selected' action."""
        user_pks = list(queryset.values_list('pk', flat=True))
        _cleanup_before_user_delete(user_pks)
        # Use ForceDeleteCollector so missing tables (e.g. authtoken_token)
        # don't abort the ORM collection phase.
        model = queryset.model
        using = router.db_for_write(model)
        objs = list(model._default_manager.using(using).filter(pk__in=user_pks))
        collector = ForceDeleteCollector(using=using)
        collector.collect_force(objs)
        collector.delete()
