import json
import os
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.common.outbound import urlopen

from .ai import integration_settings


def verify_bot(request, action):
    config = integration_settings()
    if not config.recaptcha_enabled:
        return
    token = request.headers.get("X-Bot-Token", "")
    secret = os.getenv(config.recaptcha_secret_env_var, "")
    if not token or len(token) > 4096 or not secret or not config.recaptcha_hostname:
        raise ValidationError("Complete the security check and try again.")
    outbound = Request(
        "https://www.google.com/recaptcha/api/siteverify",
        data=urlencode({"secret": secret, "response": token}).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(outbound, timeout=10) as response:
            result = json.load(response)
        score = Decimal(str(result.get("score", "-1")))
        timestamp = parse_datetime(result.get("challenge_ts", ""))
        age = (
            (timezone.now() - timestamp).total_seconds()
            if timestamp and timezone.is_aware(timestamp)
            else 9999
        )
        valid = (
            result.get("success") is True
            and not result.get("error-codes")
            and score.is_finite()
            and score >= config.recaptcha_min_score
            and result.get("action") == action
            and str(result.get("hostname", "")).casefold()
            == config.recaptcha_hostname.casefold()
            and -30 <= age <= 120
        )
        if not valid:
            raise ValueError
    except (
        HTTPError,
        URLError,
        TimeoutError,
        ValueError,
        TypeError,
        AttributeError,
        InvalidOperation,
    ) as error:
        raise ValidationError("The security check failed. Please retry.") from error
