# products/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from apps.product.product_image_view import ProductImageDeleteView, ProductImageUploadView, ProductImagesListView, ImagesListView, ProductImageDetailView
from .views import ProductCategoryViewSet, ProductMinimumStockViewSet, ProductSampleViewSet, ProductTypesAPIView, ProductUOMViewSet, ProductViewSet, UnitOfMeasureViewSet

router = DefaultRouter()
router.register(r'products', ProductViewSet, basename='product')
router.register(r'product-samples', ProductSampleViewSet, basename='product-sample')
router.register(r'product-uoms', ProductUOMViewSet, basename='product-uom')
router.register(r'product-minimum-stocks', ProductMinimumStockViewSet, basename='product-minimum-stock')
router.register(r'units-of-measure', UnitOfMeasureViewSet, basename='unit-of-measure')
router.register(r'product-categories', ProductCategoryViewSet, basename='product-category')

urlpatterns = router.urls

urlpatterns = [
    path('product-types/', ProductTypesAPIView.as_view(), name='product_type_choices'),
    path("images/", ImagesListView.as_view(), name="all-images-list"),
    path("images/<int:product_id>/", ProductImagesListView.as_view(), name="product-images-list"),
    path("upload-image/", ProductImageUploadView.as_view(), name="product-image-upload"),
    path('image/<int:image_id>/', ProductImageDetailView.as_view(), name='product-image-detail'),
    path("<int:pk>/delete-image/", ProductImageDeleteView.as_view(), name="product-image-delete"),
    path('', include(router.urls))
]