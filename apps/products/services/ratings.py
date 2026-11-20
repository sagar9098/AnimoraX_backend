from django.db.models import Avg, Count, FloatField, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce


def with_public_rating(queryset):
    """Annotate approved review average and count without join fan-out."""
    from apps.engagement.models import ModerationStatus, ProductReview

    approved = ProductReview.objects.filter(
        product=OuterRef("pk"),
        status=ModerationStatus.APPROVED,
    ).values("product")
    return queryset.annotate(
        rating_average=Subquery(
            approved.annotate(value=Avg("rating")).values("value")[:1],
            output_field=FloatField(),
        ),
        rating_count=Coalesce(
            Subquery(
                approved.annotate(value=Count("id")).values("value")[:1],
                output_field=IntegerField(),
            ),
            0,
        ),
    )
