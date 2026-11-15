from rest_framework import viewsets, status
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from apps.companies.views import CompanyScopedViewSet
from .serializers import LoginSerializer, PermissionSerializer, RoleSerializer, User, UserCreateUpdateSerializer, UserSerializer
from .models import Permission, Role

# -------------------------
# Login View
# -------------------------
@api_view(['POST'])
@permission_classes([AllowAny])
def login(request):
    """
    User login endpoint
    Returns user info + JWT tokens
    """
    serializer = LoginSerializer(data=request.data, context={'request': request})
    if serializer.is_valid(raise_exception=True):
        user = serializer.validated_data['user_instance']  # <-- user instance
        refresh = RefreshToken.for_user(user)

        return Response({
            # 'user': serializer.get_user_data(user),  # pass user explicitly
            'user': UserSerializer(user, context={'request': request}).data,
            'access_token': str(refresh.access_token),
            'refresh_token': str(refresh),
            'message': 'Login successful'
        }, status=status.HTTP_200_OK)

    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# -------------------------
# Refresh JWT Token
# -------------------------
@api_view(["POST"])
@permission_classes([AllowAny])
def refresh_token(request):
    """
    Refresh access token using refresh token
    """
    refresh_token = request.data.get("refresh_token")
    if not refresh_token:
        return Response({"detail": "Refresh token required"}, status=status.HTTP_400_BAD_REQUEST)

    try:
        refresh = RefreshToken(refresh_token)
        return Response({"access_token": str(refresh.access_token)}, status=status.HTTP_200_OK)
    except Exception:
        return Response({"detail": "Invalid refresh token"}, status=status.HTTP_401_UNAUTHORIZED)


# -------------------------
# Get current user info
# -------------------------
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def me(request):
    """
    Return current logged-in user info
    Requires JWT access token in header:
    Authorization: Bearer <access_token>
    """
    user = request.user
    serializer = UserSerializer(user, context={'request': request})
    return Response(serializer.data, status=status.HTTP_200_OK)


# -------------------------
# Logout (JWT blacklist)
# -------------------------
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout(request):
    """
    Logout user by blacklisting refresh token
    Client should send the refresh token in body
    """
    refresh_token = request.data.get('refresh_token')
    if not refresh_token:
        return Response({"detail": "Refresh token required"}, status=status.HTTP_400_BAD_REQUEST)

    try:
        token = RefreshToken(refresh_token)
        token.blacklist()  # Requires SimpleJWT blacklist app
        return Response({'message': 'Successfully logged out'}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({'detail': 'Invalid token or token already blacklisted'}, status=status.HTTP_400_BAD_REQUEST)


class UserViewSet(CompanyScopedViewSet):
    queryset = User.objects.filter(is_superuser=False).all()
    permission_classes = [IsAuthenticated]
    search_fields = ["full_name", "email", "username"]

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return UserCreateUpdateSerializer
        return UserSerializer

class AuthRolesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company_id = request.query_params.get("company")
        company = request.user.companies.get(id=company_id)

        roles = list(
            company.roles.all().values("name", "level")
        )

        auth_roles = {}

        for role in roles:
            allowed = [
                r["name"]
                for r in roles
                if r["level"] >= role["level"]
            ]
            auth_roles[role["name"]] = allowed

        # special case
        auth_roles["onlyGuest"] = []

        return Response(auth_roles)

class RolesViewSet(CompanyScopedViewSet):
    queryset = Role.objects.exclude(name='admin').order_by('name')
    permission_classes = [IsAuthenticated]
    search_fields = ["name", "display_name"]

    def get_queryset(self):
        # Superuser bypass: fetch roles for any company via ?company_id=
        company_id = self.request.query_params.get('company_id')
        if company_id and self.request.user.is_superuser:
            return Role.objects.exclude(name='admin').filter(
                company_id=company_id
            ).order_by('name')
        return super().get_queryset()

    def get_serializer_class(self):
        return RoleSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def perform_create(self, serializer):
        company_id = self.request.headers.get('x-company-id')

        if not company_id:
            raise ValidationError("x-company-id header is required")

        serializer.save(company_id=company_id)

class PermissionViewSet(ModelViewSet):
    queryset = Permission.objects.filter(is_active=True).order_by('module', 'order')
    serializer_class = PermissionSerializer

    def perform_destroy(self, instance):
        # Prevent deleting system permissions
        if instance.is_system:
            raise Exception("System permissions cannot be deleted")
        instance.delete()