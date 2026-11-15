from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from .views import delete_attachment

urlpatterns = [
    path("delete/<int:pk>/", delete_attachment, name="delete_attachment"),
]

# serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)