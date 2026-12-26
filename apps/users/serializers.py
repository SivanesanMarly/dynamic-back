from rest_framework import serializers
from django.contrib.auth import get_user_model, authenticate
from apps.companies.models import Company
from apps.users.models import Permission, Role, UserCompany, UserRole
from apps.companies.serializers import CompanySerializer

User = get_user_model()

# -------------------
# Login + Profile Serializer
# -------------------
class LoginSerializer(serializers.Serializer):
    # username = serializers.CharField(required=True)
    email_or_username = serializers.CharField(required=True)
    password = serializers.CharField(write_only=True, required=True, style={'input_type': 'password'})
    company_id = serializers.IntegerField(required=False, write_only=True)

    user = serializers.SerializerMethodField(read_only=True)

    def validate(self, attrs):
        identifier = attrs.get('email_or_username')
        password = attrs.get('password')
        company_id = attrs.get('company_id')

        if not identifier or not password:
            raise serializers.ValidationError("Both username and password are required.")

        # Determine if identifier is an email
        if "@" in identifier:
            try:
                user_obj = User.objects.get(email=identifier)
                username = user_obj.username
            except User.DoesNotExist:
                raise serializers.ValidationError("Invalid email or password")
        else:
            username = identifier

        user = authenticate(username=username, password=password)
        if not user:
            raise serializers.ValidationError("Invalid username or password.")
        if not user.is_active:
            raise serializers.ValidationError("User account is disabled.")

        # Optional company check
        if company_id and not user.is_superuser:
            if not user.companies.filter(id=company_id).exists():
                raise serializers.ValidationError("User does not belong to this company.")

        attrs['user_instance'] = user
        return attrs

    def get_user_data(self, user):
        companies_data = []
        all_perm_codes = (
            list(Permission.objects.filter(is_active=True).values_list("code", flat=True))
            if user.is_superuser
            else None
        )
        for company in user.companies.all():
            roles = [r.name for r in user.roles.filter(company=company)]
            if user.is_superuser and "admin" not in [r.lower() for r in roles]:
                roles.append("admin")
            permissions = (
                set(all_perm_codes)
                if user.is_superuser
                else set(user.get_all_permissions(company=company))
            )
            companies_data.append({
                "id": company.id,
                "name": company.name,
                "roles": roles,
                "permissions": list(permissions)
            })

        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "full_name": user.get_full_name() or user.username,
            "is_active": user.is_active,
            "is_staff": user.is_staff,
            "is_superuser": user.is_superuser,
            "companies": companies_data
        }

# -------------------
# Permission Serializer
# -------------------
class PermissionSimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ['id', 'code', 'name', 'module', 'action']

class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ['id', 'code', 'name', 'description', 'module', 'action', 'order']

# -------------------
# Role Serializer
# -------------------
class RoleSerializer(serializers.ModelSerializer):
    # ✅ Read: full permission objects
    permissions = PermissionSimpleSerializer(many=True, read_only=True)

    # ✅ Write: accept permission IDs
    permission_ids = serializers.PrimaryKeyRelatedField(
        queryset=Permission.objects.all(),
        many=True,
        write_only=True,
        source='permissions'
    )
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_id = serializers.IntegerField(source='company.id', read_only=True)

    class Meta:
        model = Role
        fields = ['id', 'name', 'display_name', 'company_id', 'company_name', 'permissions', 'permission_ids', 'is_active']

# -------------------
# User Serializer
# -------------------
class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    roles = RoleSerializer(many=True, read_only=True)
    auth_role = serializers.SerializerMethodField()  # global roles (all companies)
    role = serializers.SerializerMethodField()  # global roles (all companies)
    custom_permissions = PermissionSerializer(many=True, read_only=True)
    permissions = serializers.SerializerMethodField()
    companies = serializers.SerializerMethodField()
    default_company = serializers.SerializerMethodField()  # NEW
    auth_roles = serializers.SerializerMethodField()  # NEW

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name', 'full_name',
            'is_active', 'is_staff', 'is_superuser',
            'role', 'auth_role', 'roles', 'custom_permissions', 'permissions', 'companies', 'default_company', 'auth_roles'
        ]

    def get_full_name(self, obj):
        return obj.get_full_name() or obj.username

    def get_role(self, obj):
        """Return all role names for the user globally (across all companies)"""
        roles = [role.name for role in obj.roles.all()]
        if obj.is_superuser and 'admin' not in [r.lower() for r in roles]:
            roles.append('admin')
        if roles:
            roles.append('authenticated')
        return roles

    def get_auth_role(self, obj):
        """Return all role names for the user globally (across all companies)"""
        roles = [role.name for role in obj.roles.all()]
        if obj.is_superuser:
            if 'admin' not in [r.lower() for r in roles]:
                roles.append('admin')
            roles.append('superuser')
        if roles:
            roles.append('authenticated')
        return roles

    def get_company_roles(self, obj):
        """
        Return roles grouped by company_id:
        {
            1: ["Manager", "Editor"],
            2: ["Viewer"]
        }
        """
        data = {}
        for company in obj.companies.all():
            company_roles = obj.roles.filter(company=company)
            data[company.id] = [role.name for role in company_roles]
        return data

    def get_permissions(self, obj):
        if obj.is_superuser:
            all_codes = Permission.objects.filter(is_active=True).values_list("code", flat=True)
            return {code: True for code in all_codes}

        request = self.context.get("request")
        company = getattr(request, "company", None)

        if not company:
            return {}

        if request.user.is_superuser:
            # Only roles for this company
            role_permissions = Permission.objects.filter(
                roles__users=obj,
            )
        else:
            role_permissions = Permission.objects.filter(
                roles__users=obj,
                roles__company=company
            )

        # Custom permissions (optional: also scope if needed)
        custom_permissions = obj.custom_permissions.all()

        combined = set(p.code for p in role_permissions.union(custom_permissions))

        return {code: True for code in combined}

    def get_auth_roles(self, obj):
        company = obj.companies.first()
        if not company:
            return {"onlyGuest": []}

        roles = list(company.roles.all().values_list("name", flat=True))
        roles = sorted(roles)  # deterministic order

        auth_roles = {}

        for i, role in enumerate(roles):
            auth_roles[role] = roles[:i + 1]

        auth_roles["authenticated"] = roles  # all roles — any log

        auth_roles["onlyGuest"] = []
        return auth_roles

    def get_companies(self, obj):
        return [{"id": c.id, "name": c.name} for c in obj.companies.all()]

    def get_default_company(self, obj):
        """
        Returns a default company for the user.
        For example, the first company in the list, or you can set a 'default' flag in Company model.
        """
        first_company = obj.companies.first()
        if first_company:
            return CompanySerializer(first_company).data
        return None

class UserCreateUpdateSerializer(serializers.ModelSerializer):
    is_active = serializers.BooleanField(required=False, default=True)
    # role = serializers.PrimaryKeyRelatedField(
    #     queryset=Role.objects.all(),
    #     required=False
    # )
    company_ids = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.filter(is_deleted=False),
        many=True,
        required=False,
        write_only=True
    )
    role_ids = serializers.PrimaryKeyRelatedField(
        queryset=Role.objects.all(),
        many=True,
        required=False,
        write_only=True
    )

    class Meta:
        model = User
        fields = (
            "username",
            "email",
            "password",
            "first_name",
            "last_name",
            # "roles",
            # "role",
            "role_ids",
            "is_active",
            "company_ids",
        )
        extra_kwargs = {
            "password": {"write_only": True}
        }

    def create(self, validated_data):
        request = self.context.get("request")
        company_ids = validated_data.pop("company_ids", [])
        roles = validated_data.pop("roles", [])
        role = validated_data.pop("role", None)
        role_ids = validated_data.pop("role_ids", [])
        scoped_company = getattr(request, "company", None)

        user = User.objects.create_user(**validated_data)

        if request.user.is_superuser and company_ids:
            for company_obj in company_ids:
                UserCompany.objects.get_or_create(user=user, company=company_obj)
        elif scoped_company:
            UserCompany.objects.get_or_create(user=user, company=scoped_company)

        if role_ids:
            for role_obj in role_ids:
                UserRole.objects.get_or_create(user=user, role=role_obj)
        elif role:
            UserRole.objects.create(user=user, role=role)

        return user

    def update(self, instance, validated_data):
        request = self.context.get("request")
        company_ids = validated_data.pop("company_ids", None)
        roles = validated_data.pop("roles", None)
        password = validated_data.pop("password", None)
        role = validated_data.pop("role", None)
        role_ids = validated_data.pop("role_ids", None)  # None = not sent; [] = clear all
        scoped_company = getattr(request, "company", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        if password:
            instance.set_password(password)

        instance.save()

        if company_ids is not None and request.user.is_superuser:
            instance.usercompany_set.all().delete()
            for company_obj in company_ids:
                UserCompany.objects.get_or_create(user=instance, company=company_obj)
        elif scoped_company and company_ids is None:
            instance.usercompany_set.all().delete()
            UserCompany.objects.get_or_create(user=instance, company=scoped_company)

        if role_ids is not None:
            instance.userrole_set.all().delete()
            for role_obj in role_ids:
                UserRole.objects.get_or_create(user=instance, role=role_obj)
        elif role:
            instance.userrole_set.all().delete()
            UserRole.objects.create(user=instance, role=role)

        return instance