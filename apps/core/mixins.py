class SoftDeleteMixin:
    """
    Mixin for DRF ViewSets to implement soft delete instead of hard delete.
    Usage:
        class MyViewSet(SoftDeleteMixin, ModelViewSet):
            queryset = MyModel.objects.all()
            serializer_class = MyModelSerializer
    """
    def perform_destroy(self, instance):
        instance.soft_delete(user=self.request.user)
