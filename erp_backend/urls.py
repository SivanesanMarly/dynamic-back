"""
URL configuration for erp_backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('admin/', admin.site.urls),
    path("attachments/", include("apps.attachments.urls")),
    path('api/users/', include('apps.users.urls')),
    path('api/products/', include('apps.product.urls')),
    path('api/suppliers/', include('apps.suppliers.urls')),
    path('api/purchases/', include('apps.purchases.urls')),
    path("api/accounting/", include("apps.accounting.urls")),
    path("api/attachments/", include("apps.attachments.urls")),
    path("api/company/", include("apps.companies.urls")),
    path("api/bom/", include("apps.bom.urls")),
    path("api/inventory/", include("apps.inventory.urls")),
    path("api/delivery/",  include("apps.delivery.urls")),
    path("api/customers/", include("apps.customers.urls")),
    path("api/sales/",     include("apps.sales.urls")),
    path("api/supplier-rates/", include("apps.supplier_rates.urls")),
    path("api/customer-rates/", include("apps.customer_rates.urls")),
    path("api/production/", include("apps.production.urls")),
    path("api/jobwork/", include("apps.jobwork.urls")),
]

# serve media files during development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)