"""Indian-style amount in words (lakh/crore), e.g. for GST invoices."""

from decimal import ROUND_HALF_UP, Decimal

ONES = (
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
)  # fmt: skip
TENS = (
    "",
    "",
    "Twenty",
    "Thirty",
    "Forty",
    "Fifty",
    "Sixty",
    "Seventy",
    "Eighty",
    "Ninety",
)


def _below_hundred(number):
    if number < 20:
        return ONES[number]
    tens, ones = divmod(number, 10)
    return TENS[tens] + (f" {ONES[ones]}" if ones else "")


def _below_thousand(number):
    hundreds, rest = divmod(number, 100)
    words = []
    if hundreds:
        words.append(f"{ONES[hundreds]} Hundred")
    if rest:
        words.append(_below_hundred(rest))
    return " ".join(words)


def integer_in_words(number):
    if number == 0:
        return "Zero"
    parts = []
    crore, number = divmod(number, 10_000_000)
    lakh, number = divmod(number, 100_000)
    thousand, number = divmod(number, 1_000)
    if crore:
        parts.append(f"{integer_in_words(crore)} Crore")
    if lakh:
        parts.append(f"{_below_hundred(lakh)} Lakh")
    if thousand:
        parts.append(f"{_below_hundred(thousand)} Thousand")
    if number:
        parts.append(_below_thousand(number))
    return " ".join(parts)


def rupees_in_words(amount):
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees = int(value)
    paise = int((value - rupees) * 100)
    words = f"Rupees {integer_in_words(rupees)}"
    if paise:
        words += f" and {integer_in_words(paise)} Paise"
    return words + " Only"


def currency_in_words(amount, currency):
    if currency == "INR":
        return rupees_in_words(amount)
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    major = int(value)
    minor = int((value - major) * 100)
    return f"{currency} {integer_in_words(major)} and {minor:02d}/100 Only"
