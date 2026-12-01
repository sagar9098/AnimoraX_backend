from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer,
    TokenRefreshSerializer,
)

from apps.common.api_serializers import CharField, EmailField, StrictInput


class LoginInputSerializer(StrictInput, TokenObtainPairSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields[self.username_field] = EmailField(max_length=254)
        self.fields["password"] = CharField(
            max_length=4096, write_only=True, trim_whitespace=False
        )


class RefreshInputSerializer(StrictInput, TokenRefreshSerializer):
    refresh = CharField(max_length=8192)
