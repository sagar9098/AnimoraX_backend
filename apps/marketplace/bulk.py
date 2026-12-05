import csv
import hashlib
import io
import zipfile
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.db import IntegrityError, transaction
from django.http import HttpResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.catalogue.models import Brand, Category, Unit
from apps.common import api_serializers as serializers
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset
from apps.inventory.models import Inventory, Warehouse
from apps.inventory.services.stock import (
    InventoryError,
    _locked_inventory,
    adjust_inventory,
)
from apps.products.models import Product, ProductImage, ProductVariant
from apps.products.services.workflow import record_product_event

from .api import EnvelopeMixin
from .models import CatalogueImport, NamedTax
from .policies import require_feature
from .reports import safe_csv
from .tax_policies import validate_tax_locations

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
    "brand_slug",
    "warehouse_code",
    "current_stock",
    "thumbnail_asset",
    "image_asset_ids",
    "tax_ids",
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
        raise ValidationError("Upload a CSV or XLSX smaller than 2 MB.")
    raw = upload.read()
    try:
        if upload.name.lower().endswith(".xlsx"):
            from openpyxl import load_workbook

            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if (
                    len(archive.infolist()) > 2000
                    or sum(info.file_size for info in archive.infolist())
                    > 30 * 1024 * 1024
                ):
                    raise ValidationError(
                        "The spreadsheet is too large after decompression."
                    )
            book = load_workbook(
                io.BytesIO(raw), read_only=True, data_only=False, keep_links=False
            )
            try:
                sheet = book.worksheets[0]
                if (sheet.max_row or 0) > 501 or (sheet.max_column or 0) > len(COLUMNS):
                    raise ValidationError("Use the template with up to 500 data rows.")
                source = sheet.iter_rows(values_only=True)
                headers = [
                    str(value).strip() if value is not None else ""
                    for value in next(source)
                ]
                rows = []
                for row_number, values in enumerate(source, 2):
                    if row_number > 501:
                        raise ValidationError("Use at most 500 spreadsheet data rows.")
                    if not any(
                        value is not None and str(value).strip() for value in values
                    ):
                        continue
                    if len(rows) >= 500 or len(values) != len(headers):
                        raise ValidationError(
                            "Use up to 500 rows with the template columns."
                        )
                    if any(
                        isinstance(value, str) and value.startswith("=")
                        for value in values
                    ):
                        raise ValidationError(
                            "Spreadsheet formulas are not accepted. Paste values only."
                        )
                    rows.append(
                        dict(
                            zip(
                                headers,
                                (
                                    str(value).strip() if value is not None else ""
                                    for value in values
                                ),
                                strict=True,
                            )
                        )
                    )
            finally:
                book.close()
        else:
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
            headers = reader.fieldnames or []
            rows = []
            for row in reader:
                if len(rows) >= 500:
                    raise ValidationError("Import up to 500 rows per batch.")
                if None in row or any(value is None for value in row.values()):
                    raise ValidationError(
                        "A CSV row has an incorrect number of columns."
                    )
                rows.append({key: value.strip() for key, value in row.items()})
        if not REQUIRED.issubset(headers):
            raise ValidationError(
                {"columns": f"Required columns: {', '.join(sorted(REQUIRED))}"}
            )
        if len(headers) != len(set(headers)) or set(headers) - set(COLUMNS):
            raise ValidationError(
                "Use template headers without duplicate or unknown columns."
            )
        if not rows:
            raise ValidationError("The import has no product rows.")
        return rows, hashlib.sha256(raw).hexdigest()
    except ValidationError:
        raise
    except ImportError as error:
        raise ValidationError(
            "Install the backend spreadsheet dependencies before importing XLSX."
        ) from error
    except Exception as error:
        raise ValidationError(
            "The file cannot be read. Use the UTF-8 CSV or XLSX template."
        ) from error


def extras(row, actor, product, variant):
    stock = None
    warehouse = None
    if row.get("current_stock", "") != "":
        try:
            stock = Decimal(row["current_stock"])
            if (
                not stock.is_finite()
                or stock < 0
                or stock > Decimal("999999999999.999")
                or stock != stock.quantize(Decimal("0.001"))
            ):
                raise ValueError
            precision = (
                product.base_unit.decimal_precision
                if product.base_unit.allows_decimal
                else 0
            )
            if stock != stock.quantize(Decimal(1).scaleb(-precision)):
                raise ValueError
        except (ValueError, InvalidOperation) as error:
            raise ValidationError(
                "current_stock must be nonnegative and match the product "
                "unit precision."
            ) from error
        warehouse = Warehouse.objects.filter(
            seller=product.seller, code=row.get("warehouse_code", ""), is_active=True
        ).first()
        if not warehouse:
            raise ValidationError(
                "Choose an active warehouse_code belonging to this store "
                "for current_stock."
            )
        balance = Inventory.objects.filter(
            warehouse=warehouse, variant_id=variant.pk
        ).first()
        if (
            balance
            and not balance.allow_backorder
            and stock < balance.reserved_quantity
        ):
            raise ValidationError("current_stock cannot be below reserved stock.")

    def ids(value):
        try:
            result = [
                UUID(part.strip())
                for part in value.replace(";", ",").split(",")
                if part.strip()
            ]
        except ValueError as error:
            raise ValidationError(
                "Image and tax IDs must be comma-separated UUIDs."
            ) from error
        if len(result) > 100 or len(result) != len(set(result)):
            raise ValidationError("Use up to 100 distinct IDs per field.")
        return result

    image_ids = ids(row.get("image_asset_ids", ""))
    primary = ids(row.get("thumbnail_asset", ""))
    if len(primary) > 1:
        raise ValidationError("thumbnail_asset accepts one scanned image asset ID.")
    ordered_ids = list(dict.fromkeys(primary + image_ids))
    assets = list(MediaAsset.objects.filter(pk__in=ordered_ids))
    allowed_owners = (
        {actor.pk, product.seller_id}
        if actor.is_superuser or actor.groups.filter(name="admin").exists()
        else {actor.pk}
    )
    if len(assets) != len(ordered_ids) or any(
        (asset.owner_id not in allowed_owners and asset.claim_id != product.pk)
        or asset.status != "clean"
        or asset.purpose != "product_image"
        or (
            asset.claimed_at is not None
            and (asset.claim_type != "product_image" or asset.claim_id != product.pk)
        )
        for asset in assets
    ):
        raise ValidationError(
            "Use scanned product images owned by this store or the "
            "acting administrator, without another claim."
        )
    taxes = None
    if "tax_ids" in row and row["tax_ids"]:
        tax_ids = ids(row["tax_ids"])
        taxes = list(NamedTax.objects.filter(pk__in=tax_ids, is_active=True))
        if len(taxes) != len(tax_ids):
            raise ValidationError("One or more selected tax IDs are unavailable.")
        keys = [
            (tax.code, tax.country_code, tax.state.casefold().strip()) for tax in taxes
        ]
        if len(keys) != len(set(keys)):
            raise ValidationError("Select one tax per code and location.")
        validate_tax_locations(taxes)
    return stock, warehouse, assets, primary, taxes


def apply_extras(row, actor, product, variant, key):
    stock, warehouse, assets, primary, taxes = extras(row, actor, product, variant)
    if stock is not None:
        balance = _locked_inventory(warehouse=warehouse, variant=variant)
        delta = stock - balance.on_hand_quantity
        if delta:
            adjust_inventory(
                warehouse=warehouse,
                variant=variant,
                actor=actor,
                deltas={"on_hand_quantity": delta},
                reference=f"catalogue:{product.pk}",
                note="Catalogue import stock count",
                idempotency_key=f"catalogue:{key}:{variant.pk}",
                allow_admin=True,
            )
    if taxes is not None:
        product.taxes.set(taxes)
    for asset in assets:
        asset = MediaAsset.objects.select_for_update().get(pk=asset.pk)
        if not asset.claimed_at:
            claim_media_assets(
                owner=asset.owner,
                asset_ids=[asset.pk],
                purpose="product_image",
                claim_type="product_image",
                claim_id=product.pk,
            )
        elif asset.claim_type != "product_image" or asset.claim_id != product.pk:
            raise ValidationError(
                "An image was claimed by another operation. Preview again."
            )
        image, _ = ProductImage.objects.get_or_create(
            asset=asset,
            defaults={
                "product": product,
                "alt_text": product.name,
                "is_primary": False,
                "image_url": f"/api/backend/uploads/{asset.pk}/download/",
            },
        )
        if image.product_id != product.pk:
            raise ValidationError("An image belongs to another product.")
        if asset.pk in primary:
            product.images.filter(is_primary=True, variant__isnull=True).exclude(
                pk=image.pk
            ).update(is_primary=False)
            image.is_primary = True
            image.save(update_fields=("is_primary", "updated_at"))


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
    if "brand_slug" in row:
        brand = (
            Brand.objects.filter(slug__iexact=row["brand_slug"], is_active=True).first()
            if row["brand_slug"]
            else None
        )
        if row["brand_slug"] and not brand:
            raise ValidationError("The brand_slug is unavailable.")
        product.brand = brand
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
    extras(row, actor, product, variant)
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
        except (IntegrityError, InventoryError) as error:
            raise ValidationError(
                "Catalogue data changed during import. Preview again before retrying."
            ) from error

    def import_file(self, request):
        require_feature("bulk_catalogue_enabled")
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
                apply_extras(row, request.user, product, variant, key)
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
        require_feature("bulk_catalogue_enabled")
        output = request.query_params.get("output", "csv")
        if output not in {"csv", "xlsx"} or set(request.query_params) - {
            "template",
            "output",
        }:
            raise ValidationError(
                "Use output=csv or output=xlsx and optional template=true."
            )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(COLUMNS)
        if request.query_params.get("template") == "true":
            return export_response(buffer, output)
        qs = (
            ProductVariant.objects.select_related(
                "product__seller",
                "product__category",
                "product__base_unit",
                "product__brand",
            )
            .prefetch_related(
                "product__taxes", "product__images", "inventory_balances__warehouse"
            )
            .order_by("product__slug")
        )
        if not IsAdmin().has_permission(request, self):
            qs = qs.filter(product__seller=request.user)
        for variant in qs.iterator(chunk_size=500):
            product = variant.product
            balances = list(variant.inventory_balances.all())
            balance = (
                balances[0]
                if len(balances) == 1 and balances[0].warehouse.is_active
                else None
            )
            images = [
                image
                for image in product.images.all()
                if image.asset_id and not image.variant_id
            ]
            primary = next((image for image in images if image.is_primary), None)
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
                product.brand.slug if product.brand_id else "",
                balance.warehouse.code if balance else "",
                balance.on_hand_quantity if balance else "",
                str(primary.asset_id) if primary else "",
                ",".join(str(image.asset_id) for image in images),
                ",".join(str(tax.pk) for tax in product.taxes.all() if tax.is_active),
            )
            writer.writerow([safe_csv(value) for value in values])
        return export_response(buffer, output)


def export_response(buffer, output):
    if output == "xlsx":
        from openpyxl import Workbook

        book = Workbook(write_only=True)
        sheet = book.create_sheet("Catalogue")
        for row in csv.reader(io.StringIO(buffer.getvalue())):
            sheet.append(row)
        target = io.BytesIO()
        book.save(target)
        response = HttpResponse(
            target.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    else:
        response = HttpResponse(
            buffer.getvalue(), content_type="text/csv; charset=utf-8"
        )
    response["Content-Disposition"] = f'attachment; filename="catalogue.{output}"'
    response["Cache-Control"] = "private, no-store"
    return response
