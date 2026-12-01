from datetime import timedelta

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .serializers import (
    OTPSendRequestSerializer,
    OTPSendResponseSerializer,
    OTPVerifyRequestSerializer,
    OTPVerifyResponseSerializer,
)
from .services.rate_limits import OTPRateLimitExceeded
from .services.sender import OTPDeliveryUnavailable, send_platform_otp
from .services.verifier import OTPVerificationFailed, verify_platform_otp


class OTPDeliveryUnavailableError(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "OTP delivery is temporarily unavailable."
    default_code = "otp_delivery_unavailable"


class OTPSendView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = OTPSendRequestSerializer

    @extend_schema(responses={status.HTTP_201_CREATED: OTPSendResponseSerializer})
    def post(self, request):
        from apps.marketplace.bot_protection import verify_bot

        verify_bot(request, "otp_send")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            otp_request = send_platform_otp(
                **serializer.validated_data,
                requested_ip=request.META.get("REMOTE_ADDR"),
            )
        except OTPRateLimitExceeded as error:
            exception = APIException(
                detail={
                    "message": "Please wait before requesting another OTP.",
                    "retry_after_seconds": error.retry_after_seconds,
                },
                code="rate_limited",
            )
            exception.status_code = status.HTTP_429_TOO_MANY_REQUESTS
            raise exception from error
        except OTPDeliveryUnavailable as error:
            raise OTPDeliveryUnavailableError from error

        return Response(
            {
                "status": "success",
                "data": {
                    "request_id": otp_request.id,
                    "expires_at": otp_request.expires_at,
                    "resend_available_at": (
                        otp_request.created_at
                        + timedelta(seconds=settings.OTP_RESEND_DELAY_SECONDS)
                    ),
                },
            },
            status=status.HTTP_201_CREATED,
        )


class OTPVerifyView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = OTPVerifyRequestSerializer

    @extend_schema(responses={status.HTTP_200_OK: OTPVerifyResponseSerializer})
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            otp_request = verify_platform_otp(
                **serializer.validated_data,
            )
        except OTPVerificationFailed as error:
            raise ValidationError({"otp_code": "OTP verification failed."}) from error

        return Response(
            {
                "status": "success",
                "data": {
                    "verified": True,
                    "verified_at": otp_request.verified_at,
                },
            }
        )
