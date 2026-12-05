"""Generate the importable Postman collection from the Django OpenAPI schema."""

import argparse
import json
import re
from pathlib import Path

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
SCHEMA_URL = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
API_PREFIX = "/api/v1/"
UUID = "00000000-0000-4000-8000-000000000000"
VARIABLES = {
    "base_url": "http://127.0.0.1:8000",
    "email": "",
    "password": "",
    "access_token": "",
    "refresh_token": "",
    "upload_token": "",
}
FOLDER_NAMES = {
    "health": "Health and readiness",
    "auth": "Authentication",
    "admin": "Admin",
    "seller": "Seller",
    "schema": "API reference",
}
OPERATION_GUIDES = {
    "/api/v1/auth/login/": (
        "Set email and password. Successful login saves both JWTs in the collection."
    ),
    "/api/v1/auth/token/": (
        "Alias for login. Successful login saves both JWTs in the collection."
    ),
    "/api/v1/auth/token/refresh/": (
        "Uses the saved refresh token and replaces the access and refresh tokens."
    ),
    "/api/v1/auth/logout/": (
        "Revokes the saved refresh token and clears the collection tokens."
    ),
    "/api/v1/checkout/quotes/": (
        "Add in-stock items to the cart and select an eligible delivery address. "
        "Use the returned quote ID to place an order."
    ),
    "/api/v1/orders/": (
        "To place an order, pass a checkout quote and a fresh idempotency key. "
        "Reuse the key only for retries of the same order."
    ),
    "/api/v1/admin/catalogue/tax-rules/": (
        "Use an existing tax category ID and an ISO alpha-2 country_code. "
        "A blank country matches all countries. Dates are optional."
    ),
    "/api/v1/uploads/": (
        "Create an intent first. For local uploads, use its asset ID and token in "
        "the multipart content request. For remote uploads, follow the gateway "
        "instructions, then call completion."
    ),
    "/api/v1/admin/orders/": "Filter the order list by status or search term.",
}


def reference(document, obj):
    if "$ref" not in obj:
        return obj
    target = document
    for key in obj["$ref"].removeprefix("#/").split("/"):
        target = target[key.replace("~1", "/").replace("~0", "~")]
    return target


def sample(document, schema, depth=0):
    if depth > 8:
        return None
    schema = reference(document, schema)
    for key in ("example", "default", "const"):
        if key in schema:
            return schema[key]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("oneOf", "anyOf", "allOf"):
        if schema.get(key):
            return sample(document, schema[key][0], depth + 1)
    if "properties" in schema:
        return {
            name: sample(document, field, depth + 1)
            for name, field in schema["properties"].items()
            if name in schema.get("required", ())
            and not reference(document, field).get("readOnly")
        }
    if schema.get("type") == "array":
        return [sample(document, schema.get("items", {}), depth + 1)]
    if schema.get("type") in ("integer", "number"):
        return schema.get("minimum", 1)
    if schema.get("type") == "boolean":
        return True
    if schema.get("type") == "object":
        return {}
    return {
        "uuid": UUID,
        "email": "account@example.test",
        "date": "2026-12-01",
        "date-time": "2026-12-01T12:00:00Z",
        "uri": "https://example.test/",
        "decimal": "1.00",
    }.get(schema.get("format"), "replace-me")


def body_for(document, path, operation):
    content = reference(document, operation.get("requestBody", {})).get("content", {})
    if "application/json" in content:
        media = content["application/json"]
        examples = media.get("examples", {})
        example = reference(document, next(iter(examples.values()), {})).get("value")
        if example is None:
            example = (
                media["example"]
                if "example" in media
                else sample(document, media.get("schema", {}))
            )
        if path in ("/api/v1/auth/login/", "/api/v1/auth/token/"):
            example = {"email": "{{email}}", "password": "{{password}}"}
        if path in ("/api/v1/auth/token/refresh/", "/api/v1/auth/logout/"):
            example = {"refresh": "{{refresh_token}}"}
        return {
            "mode": "raw",
            "raw": json.dumps(example, indent=2),
            "options": {"raw": {"language": "json"}},
        }
    if "multipart/form-data" in content:
        schema = reference(document, content["multipart/form-data"]["schema"])
        fields = []
        for key, field in schema.get("properties", {}).items():
            field = reference(document, field)
            binary = field.get("format") == "binary" or key == "file"
            entry = {"key": key, "type": "file" if binary else "text"}
            entry.update(
                {"src": []} if binary else {"value": str(sample(document, field))}
            )
            fields.append(entry)
        return {"mode": "formdata", "formdata": fields}
    return None


def token_event(path, method):
    if method != "POST":
        return []
    if path in (
        "/api/v1/auth/login/",
        "/api/v1/auth/token/",
        "/api/v1/auth/token/refresh/",
    ):
        lines = [
            "if (pm.response.code >= 200 && pm.response.code < 300) {",
            "  const tokens = pm.response.json().data?.tokens;",
            "  if (tokens?.access) {",
            '    pm.collectionVariables.set("access_token", tokens.access);',
            "  }",
            "  if (tokens?.refresh) {",
            '    pm.collectionVariables.set("refresh_token", tokens.refresh);',
            "  }",
            "}",
        ]
    elif path == "/api/v1/auth/logout/":
        lines = [
            "if (pm.response.code >= 200 && pm.response.code < 300) {",
            '  pm.collectionVariables.unset("access_token");',
            '  pm.collectionVariables.unset("refresh_token");',
            "}",
        ]
    else:
        return []
    return [{"listen": "test", "script": {"type": "text/javascript", "exec": lines}}]


def request_item(document, path, method, operation, path_parameters):
    parameters = [
        reference(document, p)
        for p in path_parameters + operation.get("parameters", [])
    ]
    by_path_name = {p["name"]: p for p in parameters if p["in"] == "path"}
    path_names = re.findall(r"\{([^}]+)\}", path)
    colon_path = re.sub(r"\{([^}]+)\}", r":\1", path)
    query = []
    headers = []
    for parameter in parameters:
        name = parameter["name"]
        if parameter["in"] == "query":
            query.append(
                {
                    "key": name,
                    "value": "{{upload_token}}"
                    if name == "token"
                    else str(sample(document, parameter.get("schema", {}))),
                    "disabled": not parameter.get("required", False),
                    "description": parameter.get("description", ""),
                }
            )
        elif parameter["in"] == "header":
            headers.append(
                {
                    "key": name,
                    "value": "",
                    "disabled": not parameter.get("required", False),
                    "description": parameter.get("description", ""),
                }
            )

    public = {} in operation.get(
        "security", document.get("security", [])
    ) or not operation.get("security", document.get("security"))
    documented_statuses = ", ".join(operation.get("responses", {}))
    role = "Bearer access token. Check the account role and resource ownership."
    if public:
        role = "No bearer token required. Uploads or webhooks may need a signature."
    description = "\n\n".join(
        filter(
            None,
            [
                operation.get("description"),
                OPERATION_GUIDES.get(path),
                f"**Authentication.** {role}",
                f"**Documented responses.** {documented_statuses}."
                if documented_statuses
                else None,
                "Replace example values with IDs and inputs from your test setup.",
            ],
        )
    )
    active_query = "&".join(
        f"{param['key']}={param['value']}" for param in query if not param["disabled"]
    )
    request = {
        "method": method.upper(),
        "header": headers,
        "description": description,
        "url": {
            "raw": "{{base_url}}"
            + colon_path
            + ("?" + active_query if active_query else ""),
            "host": ["{{base_url}}"],
            "path": colon_path.removeprefix("/").split("/"),
            "query": query,
            "variable": [
                {
                    "key": name,
                    "value": str(
                        sample(document, by_path_name.get(name, {}).get("schema", {}))
                    ),
                    "description": by_path_name.get(name, {}).get(
                        "description", f"Replace with the {name} for this resource."
                    ),
                }
                for name in path_names
            ],
        },
    }
    if public:
        request["auth"] = {"type": "noauth"}
    body = body_for(document, path, operation)
    if body:
        request["body"] = body
    item = {
        "name": operation.get("summary")
        or f"{method.upper()} {path.removeprefix(API_PREFIX)}",
        "request": request,
    }
    events = token_event(path, method.upper())
    if events:
        item["event"] = events
    return item


def collection_for(document):
    groups = {}
    for path, operations in sorted(document["paths"].items()):
        if not path.startswith(API_PREFIX):
            continue
        prefix = path.removeprefix(API_PREFIX).split("/")[0]
        folder = FOLDER_NAMES.get(prefix, prefix.replace("-", " ").title())
        module = (
            path.removeprefix(API_PREFIX).split("/")[1]
            if prefix in ("admin", "seller")
            else ""
        )
        group = groups.setdefault(folder, {}).setdefault(module, [])
        for method in METHODS:
            if method in operations:
                group.append(
                    request_item(
                        document,
                        path,
                        method,
                        operations[method],
                        operations.get("parameters", []),
                    )
                )

    lead = ("Health and readiness", "Authentication", "API reference")
    folder_names = [name for name in lead if name in groups] + sorted(
        groups.keys() - set(lead)
    )
    folders = []
    for name in folder_names:
        modules = groups[name]
        items = modules.get("") or [
            {"name": module.replace("-", " ").title(), "item": requests}
            for module, requests in sorted(modules.items())
        ]
        folders.append({"name": name, "item": items})
    return {
        "info": {
            "name": "AnimoraX API v1",
            "schema": SCHEMA_URL,
            "description": (
                "Set base_url to the Django origin. Omit /api/v1 and trailing slash. "
                "Run Health → readiness and Authentication → login first. "
                "Keep credentials in private Postman values. "
                "Login and refresh save tokens for protected requests. "
                "Run mutating requests individually against test data. "
                "The author deployment serves licence-author endpoints. "
                "Provider integrations require sandbox credentials. "
                "See docs/POSTMAN.md for workflows and troubleshooting."
            ),
        },
        "auth": {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{access_token}}", "type": "string"}],
        },
        "variable": [
            {"key": key, "value": value, "type": "string"}
            for key, value in VARIABLES.items()
        ],
        "item": folders,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "schema",
        type=Path,
        help="JSON OpenAPI schema exported with manage.py spectacular.",
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    document = json.loads(args.schema.read_text(encoding="utf-8-sig"))
    collection = collection_for(document)
    args.output.write_text(
        json.dumps(collection, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    operations = sum(
        method in methods
        for path, methods in document["paths"].items()
        if path.startswith(API_PREFIX)
        for method in METHODS
    )
    print(f"Wrote {operations} requests to {args.output}")


if __name__ == "__main__":
    main()
