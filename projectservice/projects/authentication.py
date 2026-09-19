from rest_framework_simplejwt.authentication import JWTAuthentication



from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import authentication, exceptions

User = get_user_model()


class InternalServiceAuth(authentication.BaseAuthentication):
    """
    Microservices ke beech ka internal auth.
    Checklist / Users / etc. jaise services
    `X-Internal-Service-Token` header bhejenge.
    """

    def authenticate(self, request):
        # Header se token lo
        incoming = request.META.get("HTTP_X_INTERNAL_SERVICE_TOKEN")
        expected = getattr(settings, "INTERNAL_SERVICE_TOKEN", "")

        # Agar header hi nahi hai / setting nahi hai -> skip, next auth class chalegi (JWT)
        if not incoming or not expected:
            return None

        # Header hai but galat -> 401
        if incoming != expected:
            raise exceptions.AuthenticationFailed("Invalid internal service token")

        # Ek dummy user de do is request ke liye
        user, _ = User.objects.get_or_create(
            username="internal-projectservice",
            defaults={"is_active": True},
        )
        return (user, None)




class JWTProxyUser:
    def __init__(self, user_id=None, username="", email="", phone_number="", has_access=False, is_client=False,
                 user_access_id=None, project_id=None, building_id=None, zone_id=None, flat_id=None, roles=None,
                 superadmin=False, is_manager=False, user_type="", org=None, token_payload=None):
        self.id = user_id
        self.username = username
        self.email = email
        self.phone_number = phone_number
        self.has_access = has_access
        self.is_client = is_client
        self.user_access_id = user_access_id
        self.project_id = project_id
        self.building_id = building_id
        self.zone_id = zone_id
        self.flat_id = flat_id
        self.roles = roles or []
        self.superadmin = bool(superadmin)
        self.is_superuser = bool(superadmin)
        self.is_staff = bool(superadmin)
        self.is_manager = bool(is_manager)
        self.user_type = str(user_type or "")
        self.org = org
        self.token_payload = token_payload or {}
        self.is_authenticated = True 

class JWTRemoteAuth(JWTAuthentication):
    def get_user(self, validated_token):

        return JWTProxyUser(
            user_id=validated_token.get("user_id"),
            username=validated_token.get("username"),
            email=validated_token.get("email"),
            phone_number=validated_token.get("phone_number"),
            has_access=validated_token.get("has_access", False),
            is_client=validated_token.get("is_client", False),
            user_access_id=validated_token.get("user_access_id"),
            project_id=validated_token.get("project_id"),
            building_id=validated_token.get("building_id"),
            zone_id=validated_token.get("zone_id"),
            flat_id=validated_token.get("flat_id"),
            roles=validated_token.get("roles", []),
            superadmin=validated_token.get("superadmin", False),
            is_manager=validated_token.get("is_manager", False),
            user_type=validated_token.get("user_type", ""),
            org=validated_token.get("org"),
            token_payload=validated_token,
        )
