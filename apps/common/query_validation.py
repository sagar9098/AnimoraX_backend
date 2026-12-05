import re
import uuid
from decimal import Decimal, InvalidOperation

from django.http import JsonResponse

REPORT_MAX_PAGE_SIZE = 50_000
REPORT_PATHS = frozenset(
    {"/api/v1/admin/marketplace/reports", "/api/v1/seller/marketplace/reports"}
)


class QueryValidationMiddleware:
    """Bound query inputs before filtering, cache key construction or database work."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/api/v1/"):
            try:
                self.validate(request)
            except (ValueError, InvalidOperation) as error:
                return JsonResponse(
                    {
                        "status": "error",
                        "error": {"code": "validation_error", "details": str(error)},
                    },
                    status=400,
                )
        return self.get_response(request)

    def validate(self, request):
        for key, values in request.GET.lists():
            if len(values) != 1 or len(key) > 100 or len(values[0]) > 8192:
                raise ValueError("Query parameters must be single, bounded values.")
            value = values[0]
            if key in {"page", "page_size", "limit"} and value:
                maximum = 100 if key in {"page_size", "limit"} else 2147483647
                if key == "page_size" and request.path_info.rstrip("/") in REPORT_PATHS:
                    maximum = REPORT_MAX_PAGE_SIZE
                if (
                    not re.fullmatch(r"[0-9]{1,10}", value)
                    or not 1 <= int(value) <= maximum
                ):
                    raise ValueError(
                        f"{key} must be an integer between 1 and {maximum}."
                    )
            if key in {
                "in_stock",
                "low_stock",
                "is_active",
                "editable",
                "template",
            } and value.lower() not in {"true", "false", "1", "0", ""}:
                raise ValueError(f"{key} must be a boolean.")
            if key in {"min_price", "max_price"} and value:
                parsed = Decimal(value)
                if not parsed.is_finite() or not 0 <= parsed <= Decimal(
                    "999999999999.99"
                ):
                    raise ValueError(f"{key} must be a finite, nonnegative price.")
            if (
                key in {"order", "seller", "warehouse", "product", "inventory"}
                and value
            ):
                try:
                    uuid.UUID(value)
                except ValueError as error:
                    raise ValueError(f"{key} must be a UUID.") from error
            if key in {"search", "q"} and len(value) > 200:
                raise ValueError("Search cannot exceed 200 characters.")
        if (
            request.GET.get("min_price")
            and request.GET.get("max_price")
            and Decimal(request.GET["min_price"]) > Decimal(request.GET["max_price"])
        ):
            raise ValueError("Minimum price cannot exceed maximum price.")

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.path.startswith("/api/v1/"):
            return None
        view_class = getattr(view_func, "cls", None)
        queryset = getattr(view_class, "queryset", None)
        model = getattr(queryset, "model", None)
        errors = {}
        if model:
            for field in model._meta.fields:
                if field.choices and request.GET.get(field.name):
                    allowed = {str(key) for key, _ in field.flatchoices}
                    if request.GET[field.name] not in allowed:
                        errors[field.name] = "Choose a valid filter value."
        ordering = request.GET.get("ordering")
        allowed_ordering = getattr(view_class, "ordering_fields", None)
        if ordering and isinstance(allowed_ordering, (list, tuple)):
            allowed = {
                field[0] if isinstance(field, (list, tuple)) else field
                for field in allowed_ordering
            }
            if any(field.lstrip("-") not in allowed for field in ordering.split(",")):
                errors["ordering"] = "Choose an allowed ordering field."
        if errors:
            return JsonResponse(
                {
                    "status": "error",
                    "error": {"code": "validation_error", "details": errors},
                },
                status=400,
            )
        return None
