from django.contrib.auth import password_validation
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from apps.common import api_serializers as serializers
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset

from .models import AdminWorkspaceSettings, SellerProfile, User
from .roles import ADMIN_ROLE, DEFAULT_ROLE_NAMES
from .seller_onboarding import SellerDetailsSerializer


class UserProfileSerializer(serializers.ModelSerializer):
    admin_workspace_slug = serializers.SerializerMethodField()
    roles = serializers.SlugRelatedField(
        source="groups",
        many=True,
        read_only=True,
        slug_field="name",
    )

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "first_name",
            "last_name",
            "mobile_number",
            "billing_company_name",
            "billing_tax_country",
            "billing_tax_type",
            "billing_tax_number",
            "roles",
            "is_staff",
            "is_superuser",
            "admin_workspace_slug",
            "admin_scopes",
        )
        read_only_fields = ("id", "email", "is_staff", "is_superuser", "admin_scopes")

    def validate_mobile_number(self, value):
        return value or None

    def validate_first_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter your first name.")
        return value

    def validate(self, attrs):
        import re

        def current(key):
            return attrs.get(key, getattr(self.instance, key, "")) or ""

        country = current("billing_tax_country").strip().upper()
        number = current("billing_tax_number").strip().upper()
        kind = current("billing_tax_type")
        company = current("billing_company_name").strip()
        tax_fields_changed = any(
            key in attrs
            for key in (
                "billing_company_name",
                "billing_tax_country",
                "billing_tax_type",
                "billing_tax_number",
            )
        )
        if tax_fields_changed and country and not re.fullmatch(r"[A-Z]{2}", country):
            raise serializers.ValidationError(
                {"billing_tax_country": "Use a two-letter country code."}
            )
        if tax_fields_changed and kind and not number:
            raise serializers.ValidationError(
                {
                    "billing_tax_number": (
                        "Enter the number for the selected tax type, or clear the type."
                    )
                }
            )
        if tax_fields_changed and number:
            errors = {}
            if not company:
                errors["billing_company_name"] = (
                    "Enter the legal business name for this tax number."
                )
            if not country:
                errors["billing_tax_country"] = "Choose the tax registration country."
            if not kind:
                errors["billing_tax_type"] = "Choose a tax number type."
            from apps.marketplace.policies import business_settings

            enabled_types = set(
                business_settings().customer_tax_identifier_types
            )
            if kind not in enabled_types:
                errors["billing_tax_type"] = (
                    "This tax identifier type is not enabled by the store."
                )
            if kind == "gstin" and (
                country != "IN"
                or not re.fullmatch(
                    r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]", number
                )
            ):
                errors["billing_tax_number"] = (
                    "Enter a 15-character GSTIN with country IN."
                )
            if kind == "vat" and (
                not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{6,14}", number)
                or not number.startswith(country)
            ):
                errors["billing_tax_number"] = (
                    "Enter a VAT number starting with the selected two-letter "
                    "country code, followed by 6–14 letters or digits."
                )
            if errors:
                raise serializers.ValidationError(errors)
        for key, value in (
            ("billing_tax_country", country),
            ("billing_tax_number", number),
            ("billing_company_name", company),
        ):
            if key in attrs:
                attrs[key] = value
        return attrs

    def get_admin_workspace_slug(self, user) -> str | None:
        if not (user.is_superuser or user.groups.filter(name=ADMIN_ROLE).exists()):
            return None
        return (
            AdminWorkspaceSettings.objects.filter(pk=1)
            .values_list("workspace_slug", flat=True)
            .first()
            or ""
        )


class AdminWorkspaceSerializer(serializers.Serializer):
    slug = serializers.RegexField(
        regex=r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z",
        allow_blank=True,
        max_length=48,
    )


class AdminUserSerializer(serializers.ModelSerializer):
    roles = serializers.SlugRelatedField(
        source="groups",
        many=True,
        read_only=True,
        slug_field="name",
    )

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "first_name",
            "last_name",
            "mobile_number",
            "roles",
            "is_active",
            "is_staff",
            "is_superuser",
            "date_joined",
            "last_login",
            "deleted_at",
        )
        read_only_fields = fields


class AdminUserRoleUpdateSerializer(serializers.Serializer):
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=DEFAULT_ROLE_NAMES),
        allow_empty=True,
    )

    def validate_roles(self, value):
        return list(dict.fromkeys(value))

    def update_user(self, user):
        groups = Group.objects.filter(name__in=self.validated_data["roles"])
        user.groups.set(groups)
        return user


class SellerProfileSerializer(serializers.ModelSerializer):
    onboarding_details = SellerDetailsSerializer(required=False)
    support_mobile = serializers.CharField(
        max_length=40, required=False, allow_blank=True
    )

    def validate_store_name(self, value):
        from .seller_onboarding import clean_name

        return clean_name(value)

    validate_legal_name = validate_store_name

    def validate_support_mobile(self, value):
        from .seller_onboarding import clean_mobile

        return clean_mobile(value) if value else value

    kyc_document_asset = serializers.UUIDField(write_only=True, required=False)
    kyc_document_asset_id = serializers.UUIDField(read_only=True)
    kyc_document_url = serializers.SerializerMethodField()
    user_email = serializers.EmailField(source="user.email", read_only=True)
    reviewed_by_email = serializers.EmailField(
        source="reviewed_by.email",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = SellerProfile
        fields = (
            "id",
            "user",
            "user_email",
            "store_name",
            "store_slug",
            "onboarding_details",
            "description",
            "legal_name",
            "tax_identifier",
            "support_email",
            "support_mobile",
            "kyc_document_asset",
            "kyc_document_asset_id",
            "kyc_document_url",
            "kyc_status",
            "rejection_reason",
            "submitted_at",
            "reviewed_at",
            "reviewed_by",
            "reviewed_by_email",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "user",
            "store_slug",
            "kyc_status",
            "rejection_reason",
            "submitted_at",
            "reviewed_at",
            "reviewed_by",
            "created_at",
            "updated_at",
        )

    def validate(self, attributes):
        instance = self.instance
        if instance and instance.kyc_status == SellerProfile.KycStatus.PENDING:
            raise serializers.ValidationError(
                {"profile": "A pending KYC profile cannot be edited."}
            )
        if instance is None and "kyc_document_asset" not in attributes:
            raise serializers.ValidationError(
                {"kyc_document_asset": "Upload and scan a KYC document first."}
            )
        details = attributes.get(
            "onboarding_details", getattr(instance, "onboarding_details", {})
        )
        if details:
            from .seller_onboarding import SellerApplicationSerializer

            fields = (
                "store_name",
                "legal_name",
                "description",
                "support_email",
                "support_mobile",
                "tax_identifier",
            )
            payload = {
                key: attributes.get(key, getattr(instance, key, "")) for key in fields
            }
            payload["onboarding_details"] = details
            previous = getattr(instance, "onboarding_details", {}) or {}
            context = {
                **self.context,
                "enforce_product_setting": not instance
                or details.get("product_type") != previous.get("product_type"),
            }
            checked = SellerApplicationSerializer(data=payload, context=context)
            checked.is_valid(raise_exception=True)
            attributes.update(checked.validated_data)
        elif "tax_identifier" in attributes:
            from .seller_onboarding import clean_identifier

            attributes["tax_identifier"] = clean_identifier(
                attributes["tax_identifier"]
            )
        return attributes

    def get_kyc_document_url(self, profile):
        if profile.kyc_document_asset_id:
            return f"/api/backend/uploads/{profile.kyc_document_asset_id}/download/"
        return profile.kyc_document_url

    def _claim_document(self, profile, asset_id):
        try:
            return claim_media_assets(
                owner=self.context["request"].user,
                asset_ids=[asset_id],
                purpose=MediaAsset.Purpose.SELLER_KYC,
                claim_type="seller_kyc",
                claim_id=profile.id,
            )[0]
        except DjangoValidationError as error:
            raise serializers.ValidationError(
                {"kyc_document_asset": error.messages}
            ) from error

    def create(self, validated_data):
        asset_id = validated_data.pop("kyc_document_asset")
        with transaction.atomic():
            from .seller_onboarding import create_profile_with_slug

            profile = create_profile_with_slug(
                user=validated_data.pop("user"), **validated_data
            )
            profile.kyc_document_asset = self._claim_document(profile, asset_id)
            profile.save(update_fields=("kyc_document_asset", "updated_at"))
        return profile

    def update(self, instance, validated_data):
        asset_id = validated_data.pop("kyc_document_asset", None)
        identity_fields = {
            "store_name",
            "store_slug",
            "legal_name",
            "tax_identifier",
            "onboarding_details",
            "kyc_document_asset",
        }
        identity_changed = asset_id is not None

        def identity_value(field, value):
            return (
                {key: item for key, item in value.items() if key != "category_names"}
                if field == "onboarding_details" and isinstance(value, dict)
                else value
            )

        identity_changed = identity_changed or any(
            field in validated_data
            and identity_value(field, validated_data[field])
            != identity_value(field, getattr(instance, field))
            for field in identity_fields
        )
        with transaction.atomic():
            profile = super().update(instance, validated_data)
            if asset_id:
                profile.kyc_document_asset = self._claim_document(profile, asset_id)
                profile.save(update_fields=("kyc_document_asset", "updated_at"))
        if identity_changed and profile.kyc_status in {
            SellerProfile.KycStatus.APPROVED,
            SellerProfile.KycStatus.REJECTED,
        }:
            profile.kyc_status = SellerProfile.KycStatus.DRAFT
            profile.rejection_reason = ""
            profile.submitted_at = None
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
        return profile


class SellerKycReviewSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True)


class RegistrationRequestSerializer(serializers.ModelSerializer):
    referral_code = serializers.UUIDField(write_only=True, required=False)
    otp_request_id = serializers.UUIDField(write_only=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    password_confirm = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
    )

    class Meta:
        model = User
        fields = (
            "email",
            "otp_request_id",
            "referral_code",
            "password",
            "password_confirm",
            "first_name",
            "last_name",
            "mobile_number",
        )
        extra_kwargs = {
            "first_name": {"required": True, "allow_blank": False},
            "last_name": {"required": True, "allow_blank": False},
            "mobile_number": {"required": True, "allow_blank": False},
        }

    def validate_email(self, value):
        normalized_email = value.strip().casefold()

        if User.objects.filter(email__iexact=normalized_email).exists():
            raise serializers.ValidationError(
                "A user with this email address already exists."
            )

        return normalized_email

    def validate_mobile_number(self, value):
        return value or None

    def validate(self, attributes):
        if attributes["password"] != attributes["password_confirm"]:
            raise serializers.ValidationError(
                {"password_confirm": "Passwords do not match."}
            )

        user = User(
            email=attributes["email"],
            first_name=attributes.get("first_name", ""),
            last_name=attributes.get("last_name", ""),
        )

        try:
            password_validation.validate_password(
                attributes["password"],
                user=user,
            )
        except DjangoValidationError as error:
            raise serializers.ValidationError(
                {"password": list(error.messages)}
            ) from error

        return attributes


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()


class TokenDataSerializer(serializers.Serializer):
    tokens = TokenPairSerializer()


class TokenResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = TokenDataSerializer()


class RegistrationDataSerializer(serializers.Serializer):
    user = UserProfileSerializer()
    tokens = TokenPairSerializer()


class RegistrationResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = RegistrationDataSerializer()


class ProfileResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = UserProfileSerializer()


class LogoutRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    mobile_number = serializers.RegexField(
        regex=r"^\+[1-9]\d{7,14}$",
        max_length=16,
    )
    otp_request_id = serializers.UUIDField()
    new_password = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
    )
    new_password_confirm = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
    )

    def validate_email(self, value):
        return value.strip().casefold()

    def validate(self, attributes):
        if attributes["new_password"] != attributes["new_password_confirm"]:
            raise serializers.ValidationError(
                {"new_password_confirm": "Passwords do not match."}
            )

        user = User(
            email=attributes["email"],
            mobile_number=attributes["mobile_number"],
        )
        try:
            password_validation.validate_password(
                attributes["new_password"],
                user=user,
            )
        except DjangoValidationError as error:
            raise serializers.ValidationError(
                {"new_password": list(error.messages)}
            ) from error
        return attributes


class MessageDataSerializer(serializers.Serializer):
    message = serializers.CharField()


class MessageResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = MessageDataSerializer()
