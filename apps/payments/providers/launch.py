from urllib.parse import urlencode, urlsplit

from django.core import signing
from django.http import HttpResponse
from django.utils.html import format_html, format_html_join
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny

from .regional import callback_url

ACTIONS = {
    "senangpay": "https://app.senangpay.my/payment/",
    "senangpay-sandbox": "https://sandbox.senangpay.my/payment/",
    "liqpay": "https://www.liqpay.ua/api/3/checkout",
    "paytm": "https://secure.paytmpayments.com/theia/api/v1/showPaymentPage",
    "paytm-sandbox": "https://securestage.paytmpayments.com/theia/api/v1/showPaymentPage",
}


def launch_url(provider, adapter, fields):
    origin = urlsplit(callback_url(provider))
    token = signing.dumps(
        {"adapter": adapter, "fields": fields}, salt="payment-launch", compress=True
    )
    return f"{origin.scheme}://{origin.netloc}/api/v1/payments/launch/?" + urlencode(
        {"token": token}
    )


class HostedLaunchView(GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        parameters=[OpenApiParameter("token", str, required=True)],
        responses={(200, "text/html"): OpenApiTypes.STR},
    )
    def get(self, request):
        try:
            data = signing.loads(
                request.query_params.get("token", ""),
                salt="payment-launch",
                max_age=1800,
            )
            action = ACTIONS[data["adapter"]]
            if data["adapter"] in {"senangpay", "senangpay-sandbox"}:
                merchant = data["fields"].pop("_merchant")
                if not merchant.isdigit():
                    raise ValueError
                action += merchant
            fields = format_html_join(
                "", '<input type="hidden" name="{}" value="{}">', data["fields"].items()
            )
        except (signing.BadSignature, KeyError, TypeError, ValueError):
            return HttpResponse(
                "Payment link expired. Return to your order and retry.", status=400
            )
        html = format_html(
            '<!doctype html><html><head><meta name="referrer" content="no-referrer">'
            "<title>Continue payment</title></head><body>"
            '<form id="checkout" method="post" action="{}">{}'
            '<button type="submit">Continue to secure payment</button></form>'
            '<script>document.getElementById("checkout").submit()</script></body></html>',
            action,
            fields,
        )
        return HttpResponse(
            html,
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Frame-Options": "DENY",
            },
        )
