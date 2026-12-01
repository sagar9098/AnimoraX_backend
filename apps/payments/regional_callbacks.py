from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Payment, PaymentProvider
from .providers.helpers import checkout_url
from .services.webhooks import WebhookError, WebhookSignatureError, process_webhook


class RegionalCallbackView(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, provider_code):
        return self.receive(
            request,
            provider_code,
            urlencode(request.query_params.dict()).encode(),
            redirect=True,
        )

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request, provider_code):
        return self.receive(request, provider_code, request.body)

    def receive(self, request, provider_code, raw, redirect=False):
        try:
            event, _ = process_webhook(
                provider_code=provider_code,
                raw_body=raw,
                signature=request.query_params.get("hmac", ""),
                headers=dict(request.headers),
            )
        except WebhookSignatureError as error:
            raise PermissionDenied(str(error)) from error
        except WebhookError as error:
            raise ValidationError(str(error)) from error
        provider = PaymentProvider.objects.get(code=provider_code)
        if redirect or provider.adapter_code == "paytm":
            payment = (
                Payment.objects.select_related("order")
                .filter(
                    provider=provider, provider_payment_id=event.provider_payment_id
                )
                .first()
            )
            if payment:
                return HttpResponseRedirect(checkout_url(provider, payment))
        return Response({"status": "success", "data": {"event_status": event.status}})
