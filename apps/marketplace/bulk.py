import csv
import hashlib
import io
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.http import HttpResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.catalogue.models import Category, Unit
from apps.common import api_serializers as serializers
from apps.products.models import Product, ProductVariant
from apps.products.services.workflow import record_product_event

from .api import EnvelopeMixin
from .models import CatalogueImport
from .reports import safe_csv

COLUMNS = (
    "seller_email",
    "product_slug",
    "name",
    "category_slug",
    "unit_code",
    "description",
    "short_description",
    "sku",
    "variant_title",
    "mrp",
    "selling_price",
    "weight",
    "length",
    "width",
    "height",
    "requires_shipping",
    "hs_code",
    "country_of_origin",
    "seo_title",
    "seo_description",
)
REQUIRED = {
    "product_slug",
    "name",
    "category_slug",
    "unit_code",
    "description",
    "sku",
    "mrp",
    "selling_price",
}


def parse_file(upload):
    if upload.size > 2 * 1024 * 1024:
        raise ValidationError("Upload a CSV smaller than 2 MB.")
    raw = upload.read()
    try:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        if not REQUIRED.issubset(reader.fieldnames or []):
            raise ValidationError(
                {"columns": f"Required columns: {', '.join(sorted(REQUIRED))}"}
            )
        if len(reader.fieldnames) != len(set(reader.fieldnames)) or set(
            reader.fieldnames
        ) - set(COLUMNS):
            raise ValidationError(
                "Use the template headers without duplicates or unknown columns."
            )
        rows = []
        for row in reader:
            if len(rows) >= 500:
                raise ValidationError("Import up to 500 rows per batch.")
            if None in row or any(value is None for value in row.values()):
                raise ValidationError("A CSV row has an incorrect number of columns.")
            rows.append({key: value.strip() for key, value in row.items()})
        if not rows:
            raise ValidationError("The file contains no product rows.")
        return rows, hashlib.sha256(raw).hexdigest()
    except (UnicodeDecodeError, csv.Error) as error:
        raise ValidationError("Upload a valid UTF-8 CSV file.") from error


def prepare_row(row, actor, admin):
    seller = actor
    if admin:
        seller = User.objects.filter(
            email__iexact=row.get("seller_email", ""),
            is_active=True,
            groups__name="seller",
        ).first()
        if not seller:
            raise ValidationError("Choose an active seller_email on every row.")
    elif (
        row.get("seller_email")
        and row["seller_email"].casefold() != actor.email.casefold()
    ):
        raise PermissionDenied("Seller imports cannot target another store.")
    category = Category.objects.filter(
        slug__iexact=row["category_slug"], is_active=True
    ).first()
    unit = Unit.objects.filter(code__iexact=row["unit_code"], is_active=True).first()
    if not category or not unit:
        raise ValidationError("The category_slug or unit_code is unavailable.")
    product = Product.objects.filter(
        seller=seller, slug__iexact=row["product_slug"]
    ).first()
    if product and not admin and product.status not in {"draft", "rejected"}:
        raise ValidationError(
            "Only draft/rejected seller products can be imported. "
            "Revise published content through its review workflow."
        )
    creating = product is None
    product = product or Product(seller=seller)
    product.slug = row["product_slug"]
    product.name = row["name"]
    product.category = category
    product.base_unit = unit
    product.description = row["description"]
    for field in ("short_description", "seo_title", "seo_description"):
        if field in row:
            setattr(product, field, row[field])
    from django.core.exceptions import ValidationError as ModelError

    try:
        product.full_clean()
        variant = (
            ProductVariant.objects.filter(sku__iexact=row["sku"])
            .select_related("product")
            .first()
        )
        if variant and (
            variant.product.seller_id != seller.id or variant.product_id != product.id
        ):
            raise ValidationError("This SKU belongs to another product/store.")
        if not variant and not creating and product.variants.exists():
            raise ValidationError(
                "CSV supports simple products; add attribute combinations "
                "with the variant editor."
            )
        variant = variant or ProductVariant(product=product, is_default=True)
        variant.sku = row["sku"]
        for field in ("mrp", "selling_price"):
            value = Decimal(row[field])
            if not value.is_finite():
                raise ValueError
            setattr(variant, field, value)
        if variant.selling_price > variant.mrp:
            raise ValidationError("Selling price cannot exceed the list price.")
        for field in ("weight", "length", "width", "height"):
            if field in row:
                value = Decimal(row[field]) if row[field] else None
                if value is not None and not value.is_finite():
                    raise ValueError
                setattr(variant, field, value)
        if "requires_shipping" in row:
            if row["requires_shipping"].lower() not in {"true", "false", "1", "0"}:
                raise ValidationError("requires_shipping must be true or false.")
            variant.requires_shipping = row["requires_shipping"].lower() in {
                "true",
                "1",
            }
        for field, column in (
            ("title", "variant_title"),
            ("hs_code", "hs_code"),
            ("country_of_origin", "country_of_origin"),
        ):
            if column in row:
                setattr(variant, field, row[column])
        variant.full_clean(exclude=("product",))
    except ModelError as error:
        raise ValidationError(
            error.message_dict if hasattr(error, "message_dict") else error.messages
        ) from error
    except (ValueError, InvalidOperation) as error:
        raise ValidationError("Prices and dimensions must be valid numbers.") from error
    return product, variant, creating


class ImportSerializer(serializers.Serializer):
    file = serializers.FileField()
    commit = serializers.BooleanField(default=False)
    idempotency_key = serializers.CharField(max_length=80, required=False, default="")


class CatalogueImportView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ImportSerializer
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request):
        try:
            return self.import_file(request)
        except IntegrityError as error:
            raise ValidationError(
                "Catalogue data changed during import. Preview again before retrying."
            ) from error

    def import_file(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        rows, fingerprint = parse_file(form.validated_data["file"])
        if form.validated_data["commit"]:
            previous = CatalogueImport.objects.filter(
                idempotency_key=form.validated_data["idempotency_key"]
            ).first()
            if previous:
                if (
                    previous.actor_id != request.user.id
                    or previous.fingerprint != fingerprint
                ):
                    raise ValidationError("This import key was already used.")
                return Response(previous.result)
        admin = IsAdmin().has_permission(request, self)
        errors = []
        seen_slugs, seen_skus = set(), set()
        for index, row in enumerate(rows, 2):
            slug_key = (
                row.get("seller_email", request.user.email).casefold(),
                row["product_slug"].casefold(),
            )
            try:
                if slug_key in seen_slugs or row["sku"].casefold() in seen_skus:
                    raise ValidationError(
                        "Only one unique simple-product SKU per row/batch is supported."
                    )
                seen_slugs.add(slug_key)
                seen_skus.add(row["sku"].casefold())
                prepare_row(row, request.user, admin)
            except (ValidationError, PermissionDenied) as error:
                errors.append({"row": index, "error": error.detail})
        if errors:
            return Response(
                {"valid": False, "row_count": len(rows), "errors": errors}, status=400
            )
        if not form.validated_data["commit"]:
            return Response(
                {
                    "valid": True,
                    "row_count": len(rows),
                    "fingerprint": fingerprint,
                    "message": "Validation passed. Confirm this file to save.",
                }
            )
        key = form.validated_data["idempotency_key"]
        if not key:
            raise ValidationError("A commit idempotency key is required.")
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            previous = CatalogueImport.objects.filter(idempotency_key=key).first()
            if previous:
                if (
                    previous.actor_id != request.user.id
                    or previous.fingerprint != fingerprint
                ):
                    raise ValidationError(
                        "This import key was already used for another file."
                    )
                return Response(previous.result)
            created = updated = 0
            for row in rows:
                product, variant, creating = prepare_row(row, request.user, admin)
                product.save()
                variant.product = product
                variant.save()
                record_product_event(
                    product=product,
                    actor=request.user,
                    action="create" if creating else "update",
                    requested_ip=request.META.get("REMOTE_ADDR"),
                    details={"source": "csv_import", "fingerprint": fingerprint},
                )
                created += int(creating)
                updated += int(not creating)
            result = {
                "valid": True,
                "created": created,
                "updated": updated,
                "row_count": len(rows),
            }
            CatalogueImport.objects.create(
                actor=request.user,
                idempotency_key=key,
                fingerprint=fingerprint,
                row_count=len(rows),
                result=result,
            )
        return Response(result, status=201)


class CatalogueExportView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ImportSerializer

    def get(self, request):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="catalogue.csv"'
        writer = csv.writer(response)
        writer.writerow(COLUMNS)
        if request.query_params.get("template") == "true":
            return response
        qs = ProductVariant.objects.select_related(
            "product__seller", "product__category", "product__base_unit"
        ).order_by("product__slug")
        if not IsAdmin().has_permission(request, self):
            qs = qs.filter(product__seller=request.user)
        for variant in qs.iterator(chunk_size=500):
            product = variant.product
            values = (
                product.seller.email,
                product.slug,
                product.name,
                product.category.slug,
                product.base_unit.code,
                product.description,
                product.short_description,
                variant.sku,
                variant.title,
                variant.mrp,
                variant.selling_price,
                variant.weight,
                variant.length,
                variant.width,
                variant.height,
                str(variant.requires_shipping).lower(),
                variant.hs_code,
                variant.country_of_origin,
                product.seo_title,
                product.seo_description,
            )
            writer.writerow([safe_csv(value) for value in values])
        return response
