import json
import os
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.request import Request

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers
from apps.common.api_cache import invalidate
from apps.common.outbound import urlopen, validate_public_url
from apps.engagement.whatsapp import token_cipher
from apps.storefront.currency import get_store_currency

from .models import CurrencyConversionSettings, CurrencyRate


def conversion_settings():
    return CurrencyConversionSettings.objects.get_or_create(pk=1)[0]


def validate_rates(payload, base):
    if not isinstance(payload, dict) or payload.get("base", "").upper() != base:
        raise ValidationError("JSON base must match the store currency.")
    rates = payload.get("rates")
    if not isinstance(rates, dict) or not rates or len(rates) > 250:
        raise ValidationError("Supply 1–250 rates as an object.")
    result = {}
    for code, value in rates.items():
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z]{3}", code):
            raise ValidationError("Use uppercase three-letter currency codes.")
        try:
            rate = Decimal(str(value))
            if not rate.is_finite() or not Decimal("0.0000000001") <= rate < Decimal(
                "1000000000000"
            ):
                raise ValueError
            if code == base and rate != 1:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValidationError(f"Invalid rate for {code}.") from None
        result[code] = rate.quantize(Decimal("0.0000000001"))
    return result


@transaction.atomic
def apply_rates(payload, base):
    rates = validate_rates(payload, base)
    for code, rate in rates.items():
        CurrencyRate.objects.update_or_create(
            base_currency=base,
            code=code,
            defaults={
                "rate": rate,
                **(
                    {"is_active": False, "name": code, "symbol": code}
                    if not CurrencyRate.objects.filter(
                        base_currency=base, code=code
                    ).exists()
                    else {}
                ),
            },
        )
    transaction.on_commit(lambda: invalidate())
    return len(rates)


def sync_rates(force=False):
    now = timezone.now()
    with transaction.atomic():
        settings = conversion_settings()
        settings = CurrencyConversionSettings.objects.select_for_update().get(
            pk=settings.pk
        )
        if not settings.enabled or settings.mode == "manual":
            return {"updated": 0, "skipped": True}
        # This row lock prevents competing workers; failed requests also back off.
        if (
            settings.last_attempt_at
            and settings.last_attempt_at > now - timedelta(hours=2)
            and not force
        ):
            return {"updated": 0, "skipped": True}
        if settings.last_attempt_at and settings.last_attempt_at > now - timedelta(
            seconds=60
        ):
            return {"updated": 0, "skipped": True}
        settings.last_attempt_at = now
        settings.save(update_fields=["last_attempt_at"])
    base = get_store_currency()
    try:
        quotes = list(
            CurrencyRate.objects.filter(base_currency=base).values_list(
                "code", flat=True
            )
        )
        quotes = sorted(set(quotes or ["USD", "EUR", "GBP", "INR"]) - {base})
        if not quotes:
            quotes = sorted({"USD", "EUR", "GBP", "INR"} - {base})
        url = (
            f"https://api.frankfurter.dev/v2/rates?base={base.lower()}&quotes={','.join(quotes).lower()}"
            if settings.mode == "free"
            else settings.provider_url
        )
        validate_public_url(url)
        if settings.mode == "paid":
            from urllib.parse import urlencode

            url += ("&" if "?" in url else "?") + urlencode({"base": base})
        headers = {"Accept": "application/json"}
        if settings.mode == "paid":
            token = (
                token_cipher().decrypt(bytes(settings.encrypted_token)).decode()
                if settings.encrypted_token
                else os.getenv(settings.token_env_var, "")
            )
            if not token:
                raise ValueError("Paid provider credential is missing.")
            headers["Authorization"] = f"Bearer {token}"
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("Provider response exceeds limit.")
        payload = json.loads(raw)
        if settings.mode == "free":
            if not isinstance(payload, list) or not payload:
                raise ValueError("Invalid rate response.")
            payload = {
                "base": base,
                "rates": {
                    item["quote"].upper(): item["rate"]
                    for item in payload
                    if item["base"].upper() == base
                },
                "date": max(item["date"] for item in payload),
            }
        # Do not activate new currencies or alter checkout settings automatically.
        with transaction.atomic():
            current = CurrencyConversionSettings.objects.select_for_update().get(pk=1)
            if (
                not current.enabled
                or current.mode != settings.mode
                or current.provider_url != settings.provider_url
                or current.token_env_var != settings.token_env_var
                or bytes(current.encrypted_token) != bytes(settings.encrypted_token)
                or get_store_currency() != base
            ):
                return {"updated": 0, "skipped": True}
            count = apply_rates(payload, base)
        CurrencyConversionSettings.objects.filter(pk=1).update(
            last_success_at=now,
            last_error="",
            rate_date=str(payload.get("date", ""))[:32],
        )
        return {"updated": count, "skipped": False}
    except Exception as failure:
        CurrencyConversionSettings.objects.filter(pk=1).update(
            last_error="Rate sync failed. Previous rates retained; check configuration."
        )
        raise ValidationError(
            "Rate sync failed. Previous rates retained; check configuration."
        ) from failure


class ConversionSerializer(serializers.ModelSerializer):
    access_token = serializers.CharField(
        write_only=True, required=False, allow_blank=True, max_length=4096
    )
    token_configured = serializers.SerializerMethodField()

    def get_token_configured(self, obj):
        return bool(obj.encrypted_token)

    def update(self, instance, validated_data):
        token = validated_data.pop("access_token", "").strip()
        if token:
            instance.encrypted_token = token_cipher().encrypt(token.encode())
        return super().update(instance, validated_data)

    class Meta:
        model = CurrencyConversionSettings
        fields = (
            "enabled",
            "mode",
            "provider_url",
            "token_env_var",
            "last_attempt_at",
            "last_success_at",
            "last_error",
            "rate_date",
            "access_token",
            "token_configured",
        )
        read_only_fields = (
            "last_attempt_at",
            "last_success_at",
            "last_error",
            "rate_date",
        )

    def validate_provider_url(self, value):
        if value:
            try:
                validate_public_url(value)
            except ValueError as error:
                raise ValidationError(str(error)) from error
        return value

    def validate_token_env_var(self, value):
        if value and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", value):
            raise ValidationError("Use a server environment variable name.")
        return value

    def validate(self, attrs):
        if attrs.get(
            "mode", getattr(self.instance, "mode", "manual")
        ) == "paid" and not (
            attrs.get("provider_url", getattr(self.instance, "provider_url", ""))
            and (
                attrs.get("access_token")
                or getattr(self.instance, "encrypted_token", b"")
                or attrs.get(
                    "token_env_var", getattr(self.instance, "token_env_var", "")
                )
            )
        ):
            raise ValidationError("Paid mode needs an HTTPS bridge and access token.")
        return attrs


class ConversionAdminView(APIView):
    permission_classes = (IsUnrestrictedAdmin,)

    def get(self, request):
        return Response(
            {
                "status": "success",
                "data": {
                    "settings": ConversionSerializer(conversion_settings()).data,
                    "base": get_store_currency(),
                },
            }
        )

    def patch(self, request):
        form = ConversionSerializer(
            conversion_settings(), data=request.data, partial=True
        )
        form.is_valid(raise_exception=True)
        form.save()
        invalidate()
        return self.get(request)

    def post(self, request):
        if request.data.get("action") == "sync":
            return Response({"status": "success", "data": sync_rates(force=True)})
        if request.data.get("action") != "import":
            raise ValidationError("Unknown action.")
        count = apply_rates(request.data.get("payload"), get_store_currency())
        return Response({"status": "success", "data": {"updated": count}})
