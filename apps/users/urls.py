from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

router = DefaultRouter()
router.register(r'users', views.UserViewSet, basename='user')
router.register(r'roles', views.RolesViewSet, basename='role')
router.register(r'permissions', views.PermissionViewSet, basename='permissions')

urlpatterns = [
    # Authentication
    # path('register/', views.register, name='register'),
    path('login/', views.login, name='login'),
    path('logout/', views.logout, name='logout'),
    path("refresh/", views.refresh_token),
    path('me/', views.me, name='sign-in-with-token'),

    path('auth-roles/', views.AuthRolesView.as_view(), name='auth-roles'),


    # All viewsets
    path('', include(router.urls)),
]