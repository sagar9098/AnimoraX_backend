from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import AdminWorkspaceSettings, SellerProfile
from .permissions import IsSeller, IsUnrestrictedAdmin
from .serializers import (
    AdminWorkspaceSerializer,
    LogoutRequestSerializer,
    MessageResponseSerializer,
    PasswordResetRequestSerializer,
    ProfileResponseSerializer,
    RegistrationRequestSerializer,
    RegistrationResponseSerializer,
    SellerProfileSerializer,
    TokenResponseSerializer,
    UserProfileSerializer,
)
from .services.password_reset import (
    InvalidPasswordResetVerification,
    reset_password_with_verified_otp,
)
from .services.registration import (
    InvalidRegistrationVerification,
    RegistrationConflict,
    create_token_pair,
    register_customer,
)
from .services.session import InvalidRefreshToken, blacklist_refresh_token


class LoginView(TokenObtainPairView):
    from .token_serializers import LoginInputSerializer

    serializer_class = LoginInputSerializer
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={status.HTTP_200_OK: TokenResponseSerializer})
    def post(self, request, *args, **kwargs):
        from apps.marketplace.bot_protection import verify_bot

        verify_bot(request, "login")
        response = super().post(request, *args, **kwargs)
        response.data = {
            "status": "success",
            "data": {
                "tokens": response.data,
            },
        }
        return response


class RefreshTokenView(TokenRefreshView):
    from .token_serializers import RefreshInputSerializer

    serializer_class = RefreshInputSerializer
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={status.HTTP_200_OK: TokenResponseSerializer})
    def post(self, request, *args, **kwargs):
        from rest_framework.exceptions import AuthenticationFailed

        from .browser_refresh import signed_refresh_user
        from .models import User

        form = self.get_serializer(data=request.data)
        # Validate the strict input shape before inspecting the signed token.
        validated = form.to_internal_value(request.data)
        _, user_id = signed_refresh_user(validated["refresh"])
        with transaction.atomic():
            user = (
                User.objects.select_for_update()
                .filter(pk=user_id, is_active=True, deleted_at__isnull=True)
                .first()
            )
            if not user:
                raise AuthenticationFailed("The refresh session is unavailable.")
            response = super().post(request, *args, **kwargs)
        response.data = {
            "status": "success",
            "data": {
                "tokens": response.data,
            },
        }
        return response


class RegistrationView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = RegistrationRequestSerializer

    @extend_schema(responses={status.HTTP_201_CREATED: RegistrationResponseSerializer})
    def post(self, request):
        from apps.marketplace.bot_protection import verify_bot

        verify_bot(request, "register")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = register_customer(**serializer.validated_data)
        except InvalidRegistrationVerification as error:
            raise ValidationError(
                {
                    "otp_request_id": (
                        "A verified, unused registration OTP is required "
                        "for this mobile number."
                    )
                }
            ) from error
        except RegistrationConflict as error:
            raise ValidationError(
                {"account": "The email address or mobile number is already in use."}
            ) from error

        return Response(
            {
                "status": "success",
                "data": {
                    "user": UserProfileSerializer(user).data,
                    "tokens": create_token_pair(user),
                },
            },
            status=status.HTTP_201_CREATED,
        )


class PasswordResetView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = PasswordResetRequestSerializer

    @extend_schema(responses={status.HTTP_200_OK: MessageResponseSerializer})
    def post(self, request):
        from apps.marketplace.bot_protection import verify_bot

        verify_bot(request, "password_reset")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            reset_password_with_verified_otp(**serializer.validated_data)
        except InvalidPasswordResetVerification as error:
            raise ValidationError(
                {
                    "otp_request_id": (
                        "A recent, verified, unused password-reset OTP "
                        "is required for this account."
                    )
                }
            ) from error

        return Response(
            {
                "status": "success",
                "data": {"message": "Password reset successfully."},
            }
        )


class ProfileView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UserProfileSerializer

    @extend_schema(responses={status.HTTP_200_OK: ProfileResponseSerializer})
    def get(self, request):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(request.user).data,
            }
        )

    @extend_schema(
        request=UserProfileSerializer,
        responses={status.HTTP_200_OK: ProfileResponseSerializer},
    )
    def patch(self, request):
        serializer = self.get_serializer(
            request.user,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "status": "success",
                "data": serializer.data,
            }
        )


class AdminWorkspaceView(GenericAPIView):
    permission_classes = [IsUnrestrictedAdmin]
    serializer_class = AdminWorkspaceSerializer

    def patch(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        slug = serializer.validated_data["slug"]
        AdminWorkspaceSettings.objects.update_or_create(
            pk=1, defaults={"workspace_slug": slug}
        )
        return Response({"status": "success", "data": {"slug": slug}})


class SellerProfileView(GenericAPIView):
    permission_classes = [IsSeller]
    serializer_class = SellerProfileSerializer

    def get(self, request):
        profile = SellerProfile.objects.filter(user=request.user).first()
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(profile).data if profile else None,
            }
        )

    def patch(self, request):
        profile = SellerProfile.objects.filter(user=request.user).first()
        serializer = self.get_serializer(
            profile,
            data=request.data,
            partial=profile is not None,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(user=request.user)
        return Response({"status": "success", "data": serializer.data})


class SellerKycSubmitView(GenericAPIView):
    permission_classes = [IsSeller]
    serializer_class = SellerProfileSerializer

    def post(self, request):
        with transaction.atomic():
            try:
                profile = SellerProfile.objects.select_for_update().get(
                    user=request.user
                )
            except SellerProfile.DoesNotExist as error:
                raise ValidationError(
                    {"profile": "Create the store profile before submitting KYC."}
                ) from error
            if profile.kyc_status not in {
                SellerProfile.KycStatus.DRAFT,
                SellerProfile.KycStatus.REJECTED,
            }:
                raise ValidationError(
                    {"kyc_status": "Only draft or rejected KYC can be submitted."}
                )
            if (
                not profile.kyc_document_asset_id
                or profile.kyc_document_asset.status != "clean"
            ):
                raise ValidationError(
                    {"kyc_document_asset": "A scanned KYC document is required."}
                )
            profile.kyc_status = SellerProfile.KycStatus.PENDING
            profile.rejection_reason = ""
            profile.submitted_at = timezone.now()
            profile.reviewed_at = None
            profile.reviewed_by = None
            profile.save(
                update_fields=(
                    "kyc_status",
                    "rejection_reason",
                    "submitted_at",
                    "reviewed_at",
                    "reviewed_by",
                    "updated_at",
                )
            )
        return Response(
            {"status": "success", "data": self.get_serializer(profile).data}
        )


class LogoutView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = LogoutRequestSerializer

    @extend_schema(responses={status.HTTP_200_OK: MessageResponseSerializer})
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            blacklist_refresh_token(serializer.validated_data["refresh"])
        except InvalidRefreshToken as error:
            raise ValidationError(
                {"refresh": "The refresh token is invalid or expired."}
            ) from error

        from apps.marketplace.models import PushDevice

        PushDevice.objects.filter(user=request.user).update(is_active=False)
        return Response(
            {
                "status": "success",
                "data": {
                    "message": "Logged out successfully.",
                },
            }
        )
