from urllib.parse import urlparse

from django.http import HttpResponse, HttpResponseRedirect
from fpdf import FPDF

from apps.shipping.models import ShippingLabel
from apps.shipping.providers.base import ShippingProviderError
from apps.storefront.branding import brand_name, get_branding


def manual_label(provider, request, tracking_number):
    pdf = FPDF(format=(100, 150))
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    lines = [
        f"{brand_name(get_branding())} manual delivery label",
        provider.name,
        tracking_number,
        "RETURN" if request.reverse else "OUTBOUND",
        "To:",
    ]
    lines += [
        str(request.destination.get(key, ""))
        for key in (
            "recipient_name",
            "address_line_1",
            "address_line_2",
            "city",
            "state",
            "postal_code",
            "country_code",
            "mobile_number",
        )
    ]
    lines += [
        f"Order: {request.seller_order.seller_order_number}",
        "For manual fulfilment; not carrier postage.",
    ]
    for line in lines:
        pdf.multi_cell(
            0,
            6,
            line.encode("latin-1", "replace").decode("latin-1"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    return bytes(pdf.output())


def save_label(result, *, shipment=None, reverse_pickup=None):
    if not result.label_content and not result.label_url:
        return None
    if result.label_url and (
        urlparse(result.label_url).scheme != "https"
        or urlparse(result.label_url).username
    ):
        raise ShippingProviderError("invalid_label_url")
    return ShippingLabel.objects.create(
        shipment=shipment,
        reverse_pickup=reverse_pickup,
        content=result.label_content,
        external_url=result.label_url,
        format="pdf" if result.label_content else result.label_format,
    )


def label_response(label):
    if label.content:
        response = HttpResponse(bytes(label.content), content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="shipping-{label.id}.pdf"'
        )
    else:
        response = HttpResponseRedirect(label.external_url)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
