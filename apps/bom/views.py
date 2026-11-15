from django.core.exceptions import ValidationError, ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters as drf_filters, status, viewsets
SearchFilter = drf_filters.SearchFilter
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.bom.filters import BOMFilter, ItemAttributeFilter, ItemAttributeValueFilter, ItemVariantFilter
from apps.bom.models import BOM, ItemAttribute, ItemAttributeValue, ItemVariant, ItemVariantValue
from apps.bom.serializers import (
    BOMCopyToItemSerializer,
    BOMCopyToVariantSerializer,
    BOMCopyWithSupplierSerializer,
    BOMReadSerializer,
    BOMUpdateSerializer,
    BOMWriteSerializer,
    ItemAttributeSerializer,
    ItemAttributeValueSerializer,
    ItemVariantReadSerializer,
    ItemVariantWriteSerializer,
)
from apps.bom.services.bom_copy_service import BOMCopyService
from apps.bom.services.bom_service import BOMService


def _err(exc: Exception) -> Response:
    if hasattr(exc, "message_dict"):
        detail = exc.message_dict
    elif hasattr(exc, "messages"):
        detail = exc.messages
    else:
        detail = str(exc)
    return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)


# ======================================================================
# ItemAttribute
# ======================================================================

class ItemAttributeViewSet(viewsets.ModelViewSet):
    """
    Manage attribute types (Size, Color, Material, Finish, …).

    GET    /api/bom/attributes/
    POST   /api/bom/attributes/
    GET    /api/bom/attributes/{id}/
    PUT    /api/bom/attributes/{id}/
    DELETE /api/bom/attributes/{id}/

    Extra:
    GET    /api/bom/attributes/{id}/values/   → all values for this attribute
    """

    serializer_class = ItemAttributeSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = ItemAttributeFilter
    search_fields = ["name", "code"]

    def get_queryset(self):
        return (
            ItemAttribute.objects.filter(company=self.request.company, is_deleted=False)
            .prefetch_related("values")
            .order_by("sort_order", "name")
        )

    def perform_create(self, serializer):
        serializer.save(
            company=self.request.company,
            created_by=self.request.user,
            updated_by=self.request.user,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.values.filter(is_deleted=False).exists():
            return Response(
                {"detail": "Cannot delete attribute that has values. Delete values first."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance.soft_delete(user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="values")
    def values(self, request, pk=None):
        attr = self.get_object()
        qs = attr.values.filter(is_deleted=False).order_by("sort_order", "value")
        return Response(ItemAttributeValueSerializer(qs, many=True).data)


# ======================================================================
# ItemAttributeValue
# ======================================================================

class ItemAttributeValueViewSet(viewsets.ModelViewSet):
    """
    Manage attribute values (8 inch, Red, Nylon, …).

    GET    /api/bom/attribute-values/
    POST   /api/bom/attribute-values/
    GET    /api/bom/attribute-values/{id}/
    PUT    /api/bom/attribute-values/{id}/
    DELETE /api/bom/attribute-values/{id}/

    Filter: ?attribute=<id>
    """

    serializer_class = ItemAttributeValueSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ItemAttributeValueFilter

    def get_queryset(self):
        return (
            ItemAttributeValue.objects.filter(company=self.request.company, is_deleted=False)
            .select_related("attribute")
            .order_by("attribute__sort_order", "sort_order", "value")
        )

    def perform_create(self, serializer):
        serializer.save(
            company=self.request.company,
            created_by=self.request.user,
            updated_by=self.request.user,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.variant_assignments.exists():
            return Response(
                {"detail": "Cannot delete a value that is used in product variants."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance.soft_delete(user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ======================================================================
# ItemVariant
# ======================================================================

class ItemVariantViewSet(viewsets.ModelViewSet):
    """
    Manage product variants — each variant is a combination of attribute values.

    GET    /api/bom/variants/
    POST   /api/bom/variants/
    GET    /api/bom/variants/{id}/
    PUT    /api/bom/variants/{id}/
    DELETE /api/bom/variants/{id}/

    Extra:
    GET    /api/bom/variants/{id}/bom/   → active BOM for this variant
    """

    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ItemVariantFilter

    def get_queryset(self):
        return (
            ItemVariant.objects.filter(company=self.request.company, is_deleted=False)
            .select_related("product")
            .prefetch_related(
                "variant_values__attribute_value__attribute",
                "boms",
            )
            .order_by("product__name", "sort_order", "variant_name")
        )

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return ItemVariantWriteSerializer
        return ItemVariantReadSerializer

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = ItemVariantWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data

        company = request.company
        product = d["product"]
        av_ids = [v["attribute_value_id"] for v in d["attribute_values"]]

        # Resolve and validate attribute values
        av_map = {
            av.pk: av
            for av in ItemAttributeValue.objects.filter(
                pk__in=av_ids, company=company, is_deleted=False
            ).select_related("attribute")
        }

        for av_id in av_ids:
            if av_id not in av_map:
                return Response(
                    {"detail": f"AttributeValue ID {av_id} not found."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Check one value per attribute
        attr_ids_seen = []
        for av_id in av_ids:
            attr_id = av_map[av_id].attribute_id
            if attr_id in attr_ids_seen:
                attr_name = av_map[av_id].attribute.name
                return Response(
                    {"detail": f"Duplicate attribute '{attr_name}' in variant."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            attr_ids_seen.append(attr_id)

        variant = ItemVariant.objects.create(
            company=company,
            product=product,
            variant_code=d["variant_code"],
            variant_name="__INIT__",
            sort_order=d.get("sort_order", 0),
            notes=d.get("notes", ""),
            created_by=request.user,
            updated_by=request.user,
        )

        ItemVariantValue.objects.bulk_create([
            ItemVariantValue(
                company=company,
                variant=variant,
                attribute_value=av_map[av_id],
            )
            for av_id in av_ids
        ])

        variant.sync_name()
        variant.refresh_from_db()

        return Response(ItemVariantReadSerializer(variant).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = ItemVariantWriteSerializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data

        company = request.company

        if "variant_code" in d:
            instance.variant_code = d["variant_code"]
        if "sort_order" in d:
            instance.sort_order = d["sort_order"]
        if "notes" in d:
            instance.notes = d["notes"]
        instance.updated_by = request.user
        instance.save()

        if "attribute_values" in d:
            av_ids = [v["attribute_value_id"] for v in d["attribute_values"]]
            av_map = {
                av.pk: av
                for av in ItemAttributeValue.objects.filter(
                    pk__in=av_ids, company=company, is_deleted=False
                ).select_related("attribute")
            }

            for av_id in av_ids:
                if av_id not in av_map:
                    return Response(
                        {"detail": f"AttributeValue ID {av_id} not found."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            # Replace all variant values
            ItemVariantValue.objects.filter(variant=instance).delete()
            ItemVariantValue.objects.bulk_create([
                ItemVariantValue(
                    company=company,
                    variant=instance,
                    attribute_value=av_map[av_id],
                )
                for av_id in av_ids
            ])

        instance.sync_name()
        instance.refresh_from_db()
        return Response(ItemVariantReadSerializer(instance).data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.boms.filter(is_deleted=False).exists():
            return Response(
                {"detail": "Cannot delete a variant that has associated BOMs."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance.soft_delete(user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="bom")
    def bom(self, request, pk=None):
        variant = self.get_object()
        try:
            bom = BOMService.get_active_bom_for_item(
                item_id=variant.product_id,
                company=request.company,
                item_variant_id=variant.pk,
            )
            return Response(BOMReadSerializer(bom).data)
        except BOM.DoesNotExist:
            return Response(
                {"detail": "No active BOM found for this variant."},
                status=status.HTTP_404_NOT_FOUND,
            )


# ======================================================================
# BOM
# ======================================================================

class BOMViewSet(viewsets.ModelViewSet):
    """
    Full BOM CRUD plus copy/duplicate actions.

    Standard routes:
        list           GET    /api/bom/boms/
        create         POST   /api/bom/boms/
        retrieve       GET    /api/bom/boms/{id}/
        update         PUT    /api/bom/boms/{id}/
        partial_update PATCH  /api/bom/boms/{id}/
        destroy        DELETE /api/bom/boms/{id}/

    Extra actions:
        activate        POST /api/bom/boms/{id}/activate/
        deactivate      POST /api/bom/boms/{id}/deactivate/
        duplicate       POST /api/bom/boms/{id}/duplicate/
        copy_to_variant POST /api/bom/boms/{id}/copy-to-variant/
        copy_to_item    POST /api/bom/boms/{id}/copy-to-item/
    """

    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_class = BOMFilter

    def get_queryset(self):
        return (
            BOM.objects.filter(company=self.request.company, is_deleted=False)
            .select_related("item", "item_variant", "created_by", "updated_by")
            .prefetch_related(
                "item_variant__variant_values__attribute_value__attribute",
                "bom_items__raw_material__base_uom",
                "customers",
            )
        )

    def get_serializer_class(self):
        if self.action == "create":
            return BOMWriteSerializer
        if self.action in ("update", "partial_update"):
            return BOMUpdateSerializer
        return BOMReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = BOMWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            bom = BOMService.create_bom(
                company=request.company,
                item_id=d["item_id"],
                item_variant_id=d.get("item_variant_id"),
                supplier_id=d.get("supplier_id"),
                customer_ids=d.get("customer_ids", []),
                bom_lines=d["bom_items"],
                remarks=d.get("remarks", ""),
                user=request.user,
            )
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(bom).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = BOMUpdateSerializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            bom = BOMService.update_bom(
                bom_id=instance.pk,
                company=request.company,
                bom_lines=d.get("bom_items"),
                remarks=d.get("remarks"),
                item_variant_id=d.get("item_variant_id"),
                update_variant="item_variant_id" in d,
                supplier_id=d.get("supplier_id"),
                update_supplier="supplier_id" in d,
                customer_ids=d.get("customer_ids"),
                update_customers="customer_ids" in d,
                user=request.user,
            )
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(bom).data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            BOMService.delete_bom(instance.pk, request.company, request.user)
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], url_path="activate")
    def activate(self, request, pk=None):
        try:
            bom = BOMService.activate_bom(pk, request.company, request.user)
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(bom).data)

    @action(detail=True, methods=["post"], url_path="deactivate")
    def deactivate(self, request, pk=None):
        try:
            bom = BOMService.deactivate_bom(pk, request.company, request.user)
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(bom).data)

    @action(detail=True, methods=["post"], url_path="duplicate")
    def duplicate(self, request, pk=None):
        """Deactivate this BOM and create a new copy with version+1."""
        try:
            new_bom = BOMCopyService.duplicate_bom(pk, request.company, request.user)
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(new_bom).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="copy-to-variant")
    def copy_to_variant(self, request, pk=None):
        """
        Body: { "target_variant_id": <int> }
        Copies raw-material lines to another variant of the same product.
        """
        serializer = BOMCopyToVariantSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            new_bom = BOMCopyService.copy_bom_to_variant(
                bom_id=pk,
                target_variant_id=serializer.validated_data["target_variant_id"],
                company=request.company,
                user=request.user,
            )
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(new_bom).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="copy-to-item")
    def copy_to_item(self, request, pk=None):
        """
        Body: { "target_item_id": <int>, "target_variant_id": <int|null> }
        Copies raw-material lines to a completely different finished item.
        """
        serializer = BOMCopyToItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            new_bom = BOMCopyService.copy_bom_to_item(
                bom_id=pk,
                target_item_id=d["target_item_id"],
                target_variant_id=d.get("target_variant_id"),
                company=request.company,
                user=request.user,
            )
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(new_bom).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="next-code")
    def next_code(self, request):
        company = getattr(request, "company", None)
        if not company:
            return Response({"error": "Company not specified"}, status=400)
        count = BOM.all_objects.filter(company=company).count()
        return Response({"bom_code": f"BOM-{count + 1:06d}"})

    @action(detail=True, methods=["post"], url_path="copy-with-supplier")
    def copy_with_supplier(self, request, pk=None):
        """
        Body: { "supplier_id": <int|null> }
        Copies this BOM's raw-material lines to a new BOM linked to a different (or no) supplier.
        The source BOM is left untouched.
        """
        serializer = BOMCopyWithSupplierSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            new_bom = BOMCopyService.copy_bom_with_supplier(
                bom_id=pk,
                supplier_id=serializer.validated_data.get("supplier_id"),
                company=request.company,
                user=request.user,
            )
        except (ValidationError, ObjectDoesNotExist) as exc:
            return _err(exc)
        return Response(BOMReadSerializer(new_bom).data, status=status.HTTP_201_CREATED)
