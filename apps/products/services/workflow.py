from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.catalogue.models import CategoryAttribute

from ..models import Product, ProductAuditEvent


class ProductWorkflowConflict(Exception):
    pass


class ProductIncomplete(Exception):
    def __init__(self, missing):
        self.missing = missing
        super().__init__("Product is incomplete.")


def record_product_event(
    *,
    product,
    actor,
    action,
    requested_ip,
    from_status="",
    to_status="",
    details=None,
):
    return ProductAuditEvent.objects.create(
        product=product,
        actor=actor if actor and actor.is_authenticated else None,
        action=action,
        from_status=from_status,
        to_status=to_status,
        details=details or {},
        requested_ip=requested_ip,
    )


def editable_by_seller(product, seller):
    return product.seller_id == seller.id and product.status in {
        Product.Status.DRAFT,
        Product.Status.REJECTED,
    }


def _missing_submission_requirements(product):
    missing = []
    from apps.marketplace.policies import business_settings

    if (
        business_settings().tax_calculation_mode == "product"
        and not product.taxes.filter(is_active=True).exists()
    ):
        missing.append("Select active product taxes before submitting for review.")
    if not product.category.is_active:
        missing.append("The selected category is inactive.")
    if not product.base_unit.is_active:
        missing.append("The selected base unit is inactive.")
    if product.brand_id and not product.brand.is_active:
        missing.append("The selected brand is inactive.")

    active_variants = list(
        product.variants.filter(is_active=True).prefetch_related(
            "attribute_assignments"
        )
    )
    if not active_variants:
        missing.append("At least one active variant is required.")
    elif sum(variant.is_default for variant in active_variants) != 1:
        missing.append("Exactly one active default variant is required.")
    if not product.images.filter(is_primary=True, variant__isnull=True).exists():
        missing.append("A primary product image is required.")

    required_assignments = CategoryAttribute.objects.filter(
        category=product.category,
        is_required=True,
        attribute__is_active=True,
    )
    for assignment in required_assignments:
        if assignment.is_variant:
            for variant in active_variants:
                if not variant.attribute_assignments.filter(
                    attribute=assignment.attribute,
                    attribute_value__is_active=True,
                ).exists():
                    missing.append(
                        f"Variant {variant.sku} requires {assignment.attribute.name}."
                    )
        elif (
            not product.specifications.filter(
                attribute=assignment.attribute,
            )
            .filter(
                Q(attribute_value__isnull=True) | Q(attribute_value__is_active=True)
            )
            .exists()
        ):
            missing.append(
                f"Product specification {assignment.attribute.name} is required."
            )
    return missing


def submit_product(*, product, seller, requested_ip):
    with transaction.atomic():
        product = Product.objects.select_for_update().get(id=product.id)
        if not editable_by_seller(product, seller):
            raise ProductWorkflowConflict

        missing = _missing_submission_requirements(product)
        if missing:
            raise ProductIncomplete(missing)

        previous_status = product.status
        from apps.marketplace.policies import business_settings

        product.status = (
            Product.Status.PENDING
            if business_settings().seller_product_approval_required
            else Product.Status.APPROVED
        )
        product.submitted_at = timezone.now()
        product.reviewed_at = None
        product.reviewed_by = None
        product.rejection_reason = ""
        product.save(
            update_fields=(
                "status",
                "submitted_at",
                "reviewed_at",
                "reviewed_by",
                "rejection_reason",
                "updated_at",
            )
        )
        record_product_event(
            product=product,
            actor=seller,
            action=ProductAuditEvent.Action.SUBMIT,
            requested_ip=requested_ip,
            from_status=previous_status,
            to_status=product.status,
        )
        return product


def review_product(*, product, reviewer, approve, reason, requested_ip):
    with transaction.atomic():
        product = Product.objects.select_for_update().get(id=product.id)
        if product.status != Product.Status.PENDING:
            raise ProductWorkflowConflict
        if not approve and not reason.strip():
            raise ProductWorkflowConflict

        previous_status = product.status
        product.status = Product.Status.APPROVED if approve else Product.Status.REJECTED
        product.rejection_reason = "" if approve else reason.strip()
        product.reviewed_at = timezone.now()
        product.reviewed_by = reviewer
        product.save(
            update_fields=(
                "status",
                "rejection_reason",
                "reviewed_at",
                "reviewed_by",
                "updated_at",
            )
        )
        record_product_event(
            product=product,
            actor=reviewer,
            action=(
                ProductAuditEvent.Action.APPROVE
                if approve
                else ProductAuditEvent.Action.REJECT
            ),
            requested_ip=requested_ip,
            from_status=previous_status,
            to_status=product.status,
            details=({} if approve else {"rejection_reason": product.rejection_reason}),
        )
        return product
