from django.conf import settings
from django.core.validators import RegexValidator

from apps.common import api_serializers as serializers

from .models import OTPRequest

mobile_validator = RegexValidator(
    regex=r"^\+[1-9]\d{7,14}$",
    message="Use an international mobile number in E.164 format.",
)


class OTPSendRequestSerializer(serializers.Serializer):
    mobile_number = serializers.CharField(
        max_length=16,
        validators=(mobile_validator,),
    )
    country_code = serializers.RegexField(
        regex=r"^[A-Za-z]{2}$",
        max_length=2,
    )
    purpose = serializers.ChoiceField(choices=OTPRequest.Purpose.choices)

    def validate_country_code(self, value):
        return value.upper()


class OTPSendDataSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    expires_at = serializers.DateTimeField()
    resend_available_at = serializers.DateTimeField()


class OTPSendResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = OTPSendDataSerializer()


class OTPVerifyRequestSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    mobile_number = serializers.CharField(
        max_length=16,
        validators=(mobile_validator,),
    )
    otp_code = serializers.CharField(
        min_length=4,
        max_length=10,
        write_only=True,
    )

    def validate_otp_code(self, value):
        if not value.isdigit() or len(value) != settings.OTP_LENGTH:
            raise serializers.ValidationError(
                f"Enter the {settings.OTP_LENGTH}-digit OTP code."
            )
        return value


class OTPVerifyDataSerializer(serializers.Serializer):
    verified = serializers.BooleanField()
    verified_at = serializers.DateTimeField()


class OTPVerifyResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = OTPVerifyDataSerializer()
