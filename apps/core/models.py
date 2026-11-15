from django.db import models
from django.conf import settings
from django.utils import timezone
from apps.companies.models import Company
from django.core.exceptions import ValidationError


# ----------------------------------------------------------
# CompanyAwareModel
# ----------------------------------------------------------
class CompanyAwareModel(models.Model):
    """
    Abstract model for multi-company (tenant) support.
    Automatically adds a `company` ForeignKey and enforces company consistency.
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="%(class)ss",
        editable=False,  # always set automatically
    )

    class Meta:
        abstract = True

    def clean(self):
        """
        Ensure related objects belong to the same company.
        Override in child classes for custom validation.
        """
        # Example: Product → Category check
        for field in self._meta.get_fields():
            if field.is_relation and hasattr(self, field.name):
                related = getattr(self, field.name)
                if related and hasattr(related, "company") and related.company_id != self.company_id:
                    raise ValidationError(
                        f"{field.name} must belong to the same company."
                    )

    def save(self, *args, **kwargs):
        """
        Automatically assign company if `request` is available in context.
        Must pass `company` in kwargs if outside request context.
        """
        # Use company from kwargs if provided
        company = kwargs.pop("company", None)

        if company:
            self.company = company

        # Use default company if company still not set
        if not self.company_id:
            default_company = Company.objects.filter(is_default=True).first()
            if default_company:
                self.company = default_company
            else:
                raise ValueError(
                    "Company must be set for CompanyAwareModel instances, and no default company exists."
                )

        super().save(*args, **kwargs)

# ----------------------------------------------------------
# Custom QuerySet
# ----------------------------------------------------------
class BaseQuerySet(models.QuerySet):

    def alive(self):
        return self.filter(is_deleted=False)

    def deleted(self):
        return self.filter(is_deleted=True)

    def soft_delete(self, user=None):
        return self.update(
            is_deleted=True,
            is_active=False,
            deleted_at=timezone.now(),
            deleted_by=user
        )

    def restore(self):
        return self.update(
            is_deleted=False,
            is_active=True,
            deleted_at=None,
            deleted_by=None
        )


# ----------------------------------------------------------
# Custom Manager
# ----------------------------------------------------------
class BaseManager(models.Manager):
    def get_queryset(self):
        return BaseQuerySet(self.model, using=self._db).alive()

    def deleted(self):
        return BaseQuerySet(self.model, using=self._db).deleted()


# ----------------------------------------------------------
# BaseModel
# ----------------------------------------------------------
class BaseModel(models.Model):

    is_active = models.BooleanField(default=True)

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_deleted_by"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_created_by"
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_updated_by"
    )

    objects = BaseManager()
    all_objects = BaseQuerySet.as_manager()

    def soft_delete(self, user=None):
        self.is_deleted = True
        self.is_active = False
        self.deleted_at = timezone.now()
        if user:
            self.deleted_by = user
        self.save(update_fields=[
            "is_deleted", "is_active", "deleted_at", "deleted_by"
        ])

    def restore(self):
        self.is_deleted = False
        self.is_active = True
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=[
            "is_deleted", "is_active", "deleted_at", "deleted_by"
        ])

    def delete(self, using=None, keep_parents=False):
        self.soft_delete()

    class Meta:
        abstract = True


