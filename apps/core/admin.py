from django.contrib import admin
from django.db import models as _django_models, router
from django.db.models.deletion import Collector, ProtectedError
from django.db.utils import OperationalError, ProgrammingError
from django.contrib import messages


class ForceDeleteCollector(Collector):
    """
    Collector that treats on_delete=PROTECT like CASCADE.
    When PROTECT raises ProtectedError, we collect those objects too
    and retry until nothing is left unresolved.

    Also tolerates DB tables that are absent despite being registered in
    INSTALLED_APPS (e.g. authtoken_token when migration state diverges from
    the actual schema).
    """

    def collect_force(self, objs):
        from django.db import connection as _conn

        queue = list(objs)
        seen_pks = set()  # guard against infinite loops

        while queue:
            # Deduplicate
            new_queue = []
            for obj in queue:
                key = (type(obj), obj.pk)
                if key not in seen_pks:
                    seen_pks.add(key)
                    new_queue.append(obj)
            if not new_queue:
                break

            try:
                self.collect(new_queue, fail_on_restricted=False)
                break  # collection finished cleanly
            except ProtectedError as exc:
                # Protected objects must also be deleted — collect them next
                queue = list(exc.protected_objects)
            except (OperationalError, ProgrammingError) as exc:
                # A related table is missing from the DB (migration state
                # diverged).  No rows can exist in a missing table, so there
                # is nothing to collect — break and proceed with deletion.
                if "doesn't exist" in str(exc) or "1146" in str(exc):
                    break
                raise

        # Collector.delete() executes fast_deletes lazily via _raw_delete().
        # If a table is missing from the DB, that DELETE would also fail with
        # error 1146 — even if collect() never queried it.  Prune both
        # fast_deletes and data to only include tables that physically exist.
        with _conn.cursor() as cur:
            cur.execute("SHOW TABLES")
            existing = {row[0] for row in cur.fetchall()}

        self.fast_deletes = [
            qs for qs in self.fast_deletes
            if qs.model._meta.db_table in existing
        ]
        for model in list(self.data.keys()):
            if model._meta.db_table not in existing:
                del self.data[model]


def force_delete_selected(modeladmin, request, queryset):
    """
    Permanently delete selected records and ALL cascade/protected-related data.

    Bypasses:
    - BaseModel.delete() soft-delete override
    - on_delete=PROTECT constraints (treats them like CASCADE)
    """
    pks = list(queryset.values_list("pk", flat=True))
    if not pks:
        return

    model = queryset.model
    using = router.db_for_write(model)
    objs = list(model._default_manager.using(using).filter(pk__in=pks))

    collector = ForceDeleteCollector(using=using)
    collector.collect_force(objs)
    total, _ = collector.delete()

    modeladmin.message_user(
        request,
        f"Force deleted: {total} total record(s) across {len(deleted_counts)} model(s).",
        messages.WARNING,
    )

force_delete_selected.short_description = "Force delete selected (permanent — cascades through PROTECT)"


def soft_delete_selected(modeladmin, request, queryset):
    count = 0
    for obj in queryset:
        if hasattr(obj, "soft_delete"):
            obj.soft_delete(user=request.user)
            count += 1
    modeladmin.message_user(request, f"{count} record(s) soft-deleted.")

soft_delete_selected.short_description = "Soft delete selected"


def restore_selected(modeladmin, request, queryset):
    count = 0
    for obj in queryset:
        if hasattr(obj, "restore"):
            obj.restore()
            count += 1
    modeladmin.message_user(request, f"{count} record(s) restored.")

restore_selected.short_description = "Restore selected (undo soft-delete)"


class CompanyAwareAdmin(admin.ModelAdmin):
    """
    Base admin for CompanyAwareModel.
    - Normal users: only see their company
    - Superusers: see all
    - Automatically assign company on creation
    """
    actions = [soft_delete_selected, restore_selected, force_delete_selected]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        if hasattr(request, "company") and request.company:
            return qs.filter(company=request.company)
        return qs.none()

    def save_model(self, request, obj, form, change):
        if not obj.pk and not request.user.is_superuser:
            if hasattr(request, "company") and request.company:
                obj.company = request.company
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if not request.user.is_superuser and hasattr(request, "company") and request.company:
            if hasattr(db_field.remote_field.model, "company"):
                kwargs["queryset"] = db_field.remote_field.model.objects.filter(company=request.company)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
