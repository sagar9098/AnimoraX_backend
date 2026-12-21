"""Render a GST tax invoice PDF from an invoice's immutable snapshot."""

from datetime import datetime
from decimal import Decimal
from io import BytesIO

from fpdf import FPDF

from apps.storefront.branding import brand_name, get_branding, logo_bytes

from .models import Invoice

REPLACEMENTS = {
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
    "—": "-", "…": "...", "₹": "INR ", "×": "x", "•": "-",
    " ": " ",
}  # fmt: skip
SUPPLY_LABEL = {
    Invoice.SupplyType.INTRA_STATE: "Intra-state supply (CGST + SGST)",
    Invoice.SupplyType.INTER_STATE: "Inter-state supply (IGST)",
    Invoice.SupplyType.OTHER: "Supply outside India GST",
}
PAYMENT_LABEL = {"cod": "Cash on delivery", "online": "Online payment"}


def clean(value):
    """Core PDF fonts are Latin-1; replace anything else so rendering never fails."""
    text = str(value or "")
    for source, target in REPLACEMENTS.items():
        text = text.replace(source, target)
    return text.encode("latin-1", "replace").decode("latin-1")


def _percent(value):
    text = f"{Decimal(str(value)):f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text) + "%"


def money(value):
    return f"{Decimal(str(value)):,.2f}"


def buyer_tax_line(buyer):
    """Use only the issued snapshot, including legacy invoices' GSTIN field."""
    number = buyer.get("tax_identifier") or buyer.get("gstin")
    if not number:
        return ""
    kind = buyer.get("tax_identifier_type") or ("gstin" if buyer.get("gstin") else "")
    label = buyer.get("tax_identifier_label") or {"gstin": "GSTIN", "vat": "VAT"}.get(
        kind, "Tax ID"
    )
    return f"{label}: {number}"


def _address_lines(address):
    city_line = " ".join(
        part for part in (address.get("city"), address.get("postal_code")) if part
    )
    return [
        line
        for line in (
            address.get("line1"),
            address.get("line2"),
            address.get("landmark"),
            ", ".join(part for part in (city_line, address.get("state")) if part),
            address.get("country_code"),
        )
        if line
    ]


class InvoicePDF(FPDF):
    def __init__(self, invoice):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.invoice = invoice
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(12, 12, 12)
        self.set_title(clean(f"Tax invoice {invoice.number}"))
        self.set_author(clean(invoice.data.get("supplier", {}).get("store_name", "")))

    def footer(self):
        self.set_y(-13)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(120, 120, 130)
        self.cell(
            0,
            5,
            clean(
                "This is a computer-generated invoice and does not require a signature."
                f"   Page {self.page_no()}/{{nb}}"
            ),
            align="C",
        )

    def cancelled_mark(self):
        if self.invoice.status != Invoice.Status.CANCELLED:
            return
        with self.local_context(text_color=(220, 38, 38)):
            self.set_font("Helvetica", "B", 54)
            with self.rotation(30, x=105, y=150):
                self.text(48, 160, "CANCELLED")


def render_invoice_pdf(invoice):
    data = invoice.data
    supplier, buyer, totals = data["supplier"], data["buyer"], data["totals"]
    intra = invoice.supply_type == Invoice.SupplyType.INTRA_STATE
    pdf = InvoicePDF(invoice)
    pdf.alias_nb_pages()
    pdf.add_page()
    ink, muted, brand = (17, 17, 24), (92, 92, 107), (79, 70, 229)

    # Title block.
    branding = get_branding()
    top = pdf.get_y()
    pdf.image(
        BytesIO(logo_bytes(branding)), x=12, y=top, w=16, h=16, keep_aspect_ratio=True
    )
    pdf.set_xy(32, top)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(*ink)
    pdf.multi_cell(0, 6, clean(brand_name(branding)), new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(32)
    pdf.set_text_color(*brand)
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 9, "TAX INVOICE", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(max(top + 17, pdf.get_y()))
    pdf.set_text_color(*muted)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(
        0,
        5,
        clean(f"Sold by {supplier['store_name']}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    # Supplier (left) and invoice facts (right).
    top = pdf.get_y()
    pdf.set_text_color(*ink)
    pdf.set_font("Helvetica", "B", 10)
    pdf.multi_cell(
        100,
        5,
        clean(supplier["legal_name"] or supplier["store_name"]),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 8.5)
    for line in _address_lines(supplier["address"]):
        pdf.multi_cell(100, 4.3, clean(line), new_x="LMARGIN", new_y="NEXT")
    supplier_tax_line = buyer_tax_line(supplier)
    if supplier_tax_line:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(
            100,
            4.6,
            clean(supplier_tax_line),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_font("Helvetica", "", 8.5)
    if supplier.get("email"):
        pdf.cell(100, 4.3, clean(supplier["email"]), new_x="LMARGIN", new_y="NEXT")
    left_bottom = pdf.get_y()

    facts = [
        ("Invoice no.", invoice.number),
        ("Invoice date", invoice.issued_at.strftime("%d %b %Y")),
        ("Order no.", data["order_number"]),
        ("Package", data["package_number"]),
        ("Order date", datetime.fromisoformat(data["order_date"]).strftime("%d %b %Y")),
        ("Payment", PAYMENT_LABEL.get(data["payment_method"], data["payment_method"])),
        ("Place of supply", data.get("place_of_supply") or "-"),
    ]
    pdf.set_xy(118, top)
    for label, value in facts:
        pdf.set_x(118)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*muted)
        pdf.cell(28, 4.6, clean(label))
        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(52, 4.6, clean(value), new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(max(left_bottom, pdf.get_y()) + 4)

    # Bill to / ship to.
    pdf.set_draw_color(228, 228, 234)
    pdf.line(12, pdf.get_y(), 198, pdf.get_y())
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_text_color(*muted)
    pdf.cell(0, 4.6, "BILL TO / SHIP TO", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*ink)
    pdf.set_font("Helvetica", "B", 10)
    pdf.multi_cell(0, 5, clean(buyer["name"]), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8.5)
    if buyer.get("contact_name") and buyer["contact_name"] != buyer["name"]:
        pdf.multi_cell(
            0, 4.3, clean(buyer["contact_name"]), new_x="LMARGIN", new_y="NEXT"
        )
    tax_line = buyer_tax_line(buyer)
    if tax_line:
        pdf.multi_cell(
            0,
            4.3,
            clean(tax_line),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    for line in _address_lines(buyer["address"]):
        pdf.multi_cell(0, 4.3, clean(line), new_x="LMARGIN", new_y="NEXT")
    contact = "  |  ".join(
        part for part in (buyer.get("mobile"), buyer.get("email")) if part
    )
    if contact:
        pdf.cell(0, 4.3, clean(contact), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Line items.
    columns = [
        ("#", 7, "C"), ("Item / HSN", 58, "L"), ("Qty", 12, "R"), ("Rate", 20, "R"),
        ("Discount", 16, "R"), ("Taxable", 22, "R"), ("GST %", 12, "R"),
        ("CGST+SGST" if intra else "IGST", 19, "R"), ("Total", 20, "R"),
    ]  # fmt: skip
    pdf.set_fill_color(241, 241, 245)
    pdf.set_font("Helvetica", "B", 8)
    for label, width, align in columns:
        pdf.cell(width, 7, label, border="B", align=align, fill=True)
    pdf.ln()
    pdf.set_font("Helvetica", "", 8)
    for line in data["lines"]:
        tax_value = (
            Decimal(line["cgst"]) + Decimal(line["sgst"]) + Decimal(line["igst"])
        )
        description = clean(line["description"])
        if line.get("hsn"):
            description += f"\nHSN {clean(line['hsn'])}"
        if line.get("sku"):
            description += f"  |  SKU {clean(line['sku'])}"
        height = max(
            5,
            4.2
            * len(pdf.multi_cell(58, 4.2, description, dry_run=True, output="LINES")),
        )
        if pdf.get_y() + height > pdf.page_break_trigger:
            pdf.add_page()
        y = pdf.get_y()
        pdf.cell(7, height, str(line["number"]), align="C")
        x = pdf.get_x()
        pdf.multi_cell(58, 4.2, description)
        pdf.set_xy(x + 58, y)
        values = [
            line["quantity"], money(line["unit_price"]), money(line["discount"]),
            money(line["taxable"]), _percent(line['tax_rate']),
            money(tax_value), money(line["total"]),
        ]  # fmt: skip
        for (_, width, align), value in zip(columns[2:], values, strict=True):
            pdf.cell(width, height, value, align=align)
        pdf.ln(height)
        pdf.line(12, pdf.get_y(), 198, pdf.get_y())

    # Totals.
    pdf.ln(3)
    rows = [("Taxable value", totals["taxable"])]
    if intra:
        rows += [("CGST", totals["cgst"]), ("SGST", totals["sgst"])]
    else:
        rows += [
            (
                "IGST"
                if invoice.supply_type == Invoice.SupplyType.INTER_STATE
                else "Tax",
                totals["igst"],
            )
        ]
    rows += [("Shipping", totals["shipping"])]
    for label, value in rows:
        pdf.set_x(128)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(*muted)
        pdf.cell(40, 5.5, label)
        pdf.set_text_color(*ink)
        pdf.cell(30, 5.5, money(value), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(128)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(40, 8, clean(f"Total ({data['currency']})"), border="T")
    pdf.cell(
        30,
        8,
        money(totals["grand_total"]),
        border="T",
        align="R",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*muted)
    pdf.multi_cell(
        0,
        4.6,
        clean(f"Amount in words: {data['amount_in_words']}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.multi_cell(
        0,
        4.6,
        clean(SUPPLY_LABEL.get(invoice.supply_type, "")),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    if invoice.status == Invoice.Status.CANCELLED:
        pdf.set_text_color(220, 38, 38)
        pdf.set_font("Helvetica", "B", 9)
        pdf.multi_cell(
            0,
            5,
            "This invoice was cancelled with the order.",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.cancelled_mark()
    return bytes(pdf.output())
