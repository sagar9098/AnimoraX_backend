from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers


class ConfiguredCORSMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        origin = request.headers.get("Origin", "")
        allowed = origin in settings.CORS_ALLOWED_ORIGINS
        preflight = (
            request.method == "OPTIONS"
            and "Access-Control-Request-Method" in request.headers
        )
        if preflight:
            requested_headers = {
                value.strip().lower()
                for value in request.headers.get(
                    "Access-Control-Request-Headers", ""
                ).split(",")
                if value.strip()
            }
            valid = (
                allowed
                and request.headers["Access-Control-Request-Method"].upper()
                in settings.CORS_ALLOW_METHODS
                and requested_headers.issubset(set(settings.CORS_ALLOW_HEADERS))
            )
            response = HttpResponse(status=204 if valid else 403)
            if valid:
                response["Access-Control-Allow-Methods"] = ", ".join(
                    settings.CORS_ALLOW_METHODS
                )
                response["Access-Control-Allow-Headers"] = ", ".join(
                    settings.CORS_ALLOW_HEADERS
                )
                response["Access-Control-Max-Age"] = "600"
        else:
            response = self.get_response(request)
        if origin:
            patch_vary_headers(response, ("Origin",))
        if allowed:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Expose-Headers"] = (
                "Link, X-Report-Total-Rows, X-Report-Page, "
                "X-Report-Page-Size, X-Report-Has-Next, X-API-Cache"
            )
            if settings.CORS_ALLOW_CREDENTIALS:
                response["Access-Control-Allow-Credentials"] = "true"
        return response
