"""Safe route/method coverage ledger; mutations are guarded by demo policy.

GETs use absent object IDs, not real customer/order identifiers. This measures
route, permission and missing-object handling; it does not certify valid writes.
"""

import inspect
import json
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import Group
from django.db import transaction
from django.test import override_settings
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.marketplace.models import BusinessSettings, IntegrationSettings

ZERO = "00000000-0000-0000-0000-000000000000"
OUTPUT = Path(settings.BASE_DIR).parent / "qa/chromium/reports/security"


def concrete(pattern):
    text = str(pattern)

    def replace(match):
        kind = match.group(1) or "str"
        return (
            ZERO
            if kind == "uuid"
            else "1"
            if kind == "int"
            else "json"
            if "format" in match.group(2)
            else "audit-absent"
        )

    if hasattr(pattern, "_route"):
        text = re.sub(r"<(?:([\w]+):)?([\w]+)>", replace, text)
    # Named UUID expressions can contain nested non-capturing groups. Consume
    # the complete balanced group instead of truncating at its first ')'.
    while "(?P<" in text:
        start = text.index("(?P<")
        name_end = text.index(">", start)
        name = text[start + 4 : name_end]
        end, depth, in_class, escaped = name_end + 1, 1, False, False
        while end < len(text) and depth:
            char = text[end]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif not in_class and char == "(":
                depth += 1
            elif not in_class and char == ")":
                depth -= 1
            end += 1
        value = (
            "json" if name == "format" else "facebook" if name == "provider" else ZERO
        )
        text = text[:start] + value + text[end:]
    return (
        text.replace("^", "")
        .replace("$", "")
        .replace("\\.", ".")
        .replace("\\Z", "")
        .replace("/?", "/")
    )


def inventory(patterns, prefix=""):
    for item in patterns:
        route = prefix + concrete(item.pattern)
        if isinstance(item, URLResolver):
            yield from inventory(item.url_patterns, route)
        elif isinstance(item, URLPattern) and route.startswith("api/v1/"):
            callback = item.callback
            cls = getattr(callback, "cls", None) or getattr(
                callback, "view_class", None
            )
            actions = getattr(callback, "actions", {})
            if not cls:
                continue
            methods = sorted(
                set(actions)
                if actions
                else {
                    method.upper()
                    for method in getattr(cls, "http_method_names", [])
                    if hasattr(cls, method)
                }
            )
            methods = sorted({value.upper() for value in methods})
            serializer = getattr(cls, "serializer_class", None)
            yield {
                "path": "/" + route,
                "pattern": prefix + str(item.pattern),
                "view": cls.__module__ + "." + cls.__name__,
                "methods": methods,
                "permissions": [
                    p.__module__ + "." + p.__name__
                    for p in getattr(cls, "permission_classes", [])
                ],
                "serializer": serializer.__module__ + "." + serializer.__name__
                if serializer
                else None,
                "source": inspect.getsourcefile(cls),
                "line": inspect.getsourcelines(cls)[1],
            }


@pytest.mark.django_db
def test_all_registered_api_routes_safely():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    routes = list(
        {row["path"]: row for row in inventory(get_resolver().url_patterns)}.values()
    )
    (OUTPUT / "endpoint-inventory.json").write_text(
        json.dumps(routes, indent=2), encoding="utf8"
    )
    BusinessSettings.objects.get_or_create(pk=1)
    IntegrationSettings.objects.get_or_create(pk=1)
    users = {}
    for role in ("customer", "seller", "admin"):
        group, _ = Group.objects.get_or_create(name=role)
        user = User.objects.create(
            email=f"security-ledger-{role}@example.invalid",
            is_active=True,
            is_staff=role == "admin",
            is_superuser=role == "admin",
        )
        user.groups.add(group)
        users[role] = user
    results = []
    client = APIClient(raise_request_exception=False)
    with override_settings(
        READ_ONLY_DEMO=True,
        API_TOKEN_BUCKET_ENABLED=False,
        API_CACHE_ENABLED=False,
        DEBUG=False,
    ):
        for role in ("anonymous", "customer", "seller", "admin"):
            # Exercise each endpoint's real authentication implementation too:
            # force_authenticate would incorrectly bypass ERP-specific auth.
            client.credentials(
                **(
                    {
                        "HTTP_AUTHORIZATION": "Bearer "
                        + str(AccessToken.for_user(users[role]))
                    }
                    if role in users
                    else {}
                )
            )
            for row in routes:
                # Complex optional regex suffixes are recorded for manual mapping.
                if any(
                    character in row["path"]
                    for character in ("(", ")", "?", "[", "]", "\\")
                ):
                    results.append(
                        {
                            "path": row["path"],
                            "role": role,
                            "method": "GET",
                            "status": "NEEDS_FIXTURE",
                            "reason": "Complex regex URL requires canonical fixture",
                        }
                    )
                    continue
                if "GET" in row["methods"]:
                    try:
                        # A deliberate denied lazy write must not poison the
                        # enclosing pytest transaction for subsequent routes.
                        with transaction.atomic():
                            response = client.get(row["path"])
                        entry = {
                            "path": row["path"],
                            "role": role,
                            "method": "GET",
                            "status": response.status_code,
                        }
                        if response.status_code >= 500:
                            entry["failure"] = (
                                "Server error; response body omitted from report"
                            )
                        results.append(entry)
                    except Exception as error:
                        results.append(
                            {
                                "path": row["path"],
                                "role": role,
                                "method": "GET",
                                "status": "EXCEPTION",
                                "error_type": type(error).__name__,
                            }
                        )
                if role == "anonymous":
                    for method in (
                        value
                        for value in row["methods"]
                        if value not in {"GET", "HEAD", "OPTIONS"}
                    ):
                        from django.test import RequestFactory

                        from apps.common.request_policy import demo_session_request

                        if demo_session_request(
                            RequestFactory().generic(method, row["path"])
                        ):
                            continue
                        response = client.generic(
                            method,
                            row["path"],
                            data="{}",
                            content_type="application/json",
                        )
                        results.append(
                            {
                                "path": row["path"],
                                "role": role,
                                "method": method,
                                "status": response.status_code,
                                "scope": "Demo guard; business handler not executed",
                            }
                        )
                        if row["path"].rstrip("/") == "/api/v1/install/complete":
                            # Existing fixture users permanently close setup.
                            # The installer has its own ownership guard and is
                            # intentionally exempt from the demo write guard.
                            assert response.status_code == 404
                        else:
                            assert response.status_code == 403
            (OUTPUT / "endpoint-results.json").write_text(
                json.dumps(results, indent=2), encoding="utf8"
            )
    failures = [
        row
        for row in results
        if isinstance(row["status"], int)
        and row["status"] >= 500
        or row["status"] == "EXCEPTION"
    ]
    (OUTPUT / "endpoint-summary.json").write_text(
        json.dumps(
            {
                "registered_routes": len(routes),
                "executed_requests": sum(
                    isinstance(row["status"], int) for row in results
                ),
                "server_errors": failures,
                "fixture_required": sum(
                    row["status"] == "NEEDS_FIXTURE" for row in results
                ),
                "coverage": "Role/route and demo guard probes; absent object IDs; "
                "no valid-state business mutations",
            },
            indent=2,
        ),
        encoding="utf8",
    )
    assert not failures, f"{len(failures)} server errors; inspect endpoint-summary.json"
