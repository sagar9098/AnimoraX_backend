from django.db import IntegrityError, transaction
from django.db.models import Q, Prefetch
from django.utils import timezone
from rest_framework import mixins, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet, ModelViewSet

from apps.accounts.permissions import IsCustomer
from apps.accounts.roles import CUSTOMER_ROLE
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common.api_cache import cached_read
from apps.products.models import Product
from apps.products.services.ratings import with_public_rating

from .models import HomepageSection, RecentlyViewed, Wishlist, WishlistItem
from .serializers import (
    HomepageSectionSerializer,
    RecentlyViewedSerializer,
    WishlistItemSerializer,
)


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(
                self.get_serializer(page, many=True).data
            )
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(queryset, many=True).data,
            }
        )

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


@cached_read(list="homepage")
class HomepageSectionViewSet(
    SuccessEnvelopeMixin,
    mixins.ListModelMixin,
    GenericViewSet,
):
    permission_classes = (AllowAny,)
    serializer_class = HomepageSectionSerializer
    pagination_class = None

    def _selection(self):
        platform = self.request.query_params.get(
            "platform", HomepageSection.Platform.WEB
        )
        if platform not in {
            HomepageSection.Platform.WEB,
            HomepageSection.Platform.MOBILE,
        }:
            raise ValidationError({"platform": "Platform must be web or mobile."})
        audience = HomepageSection.Audience.GUEST
        user = self.request.user
        if (
            user
            and user.is_authenticated
            and user.groups.filter(name=CUSTOMER_ROLE).exists()
        ):
            audience = HomepageSection.Audience.CUSTOMER
        return platform, audience

    def list(self, request, *args, **kwargs):
        self._selection()
        data = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"status": "success", "data": data})

    def get_queryset(self):
        now = timezone.now()
        platform, audience = self._selection()
        return HomepageSection.objects.filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=now),
            Q(ends_at__isnull=True) | Q(ends_at__gte=now),
            platform__in=(HomepageSection.Platform.ALL, platform),
            audience__in=(HomepageSection.Audience.ALL, audience),
            is_active=True,
        )


class WishlistItemViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsCustomer,)
    serializer_class = WishlistItemSerializer
    http_method_names = ("get", "post", "patch", "delete", "head", "options")
    queryset = WishlistItem.objects.none()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        return (
            WishlistItem.objects.filter(wishlist__user=self.request.user)
            .select_related("wishlist", "preferred_variant")
            .prefetch_related(
                Prefetch(
                    "product",
                    queryset=with_public_rating(
                        Product.objects.select_related(
                            "category", "brand"
                        ).prefetch_related("images", "variants")
                    ),
                )
            )
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = serializer.validated_data["product"]
        preferred_variant = serializer.validated_data.get("preferred_variant")
        try:
            with transaction.atomic():
                wishlist, _ = Wishlist.objects.get_or_create(user=request.user)
                item, created = WishlistItem.objects.get_or_create(
                    wishlist=wishlist,
                    product=product,
                    defaults={"preferred_variant": preferred_variant},
                )
                if not created and item.preferred_variant_id != (
                    preferred_variant.id if preferred_variant else None
                ):
                    item.preferred_variant = preferred_variant
                    item.full_clean(validate_constraints=False)
                    item.save(update_fields=("preferred_variant",))
        except IntegrityError as error:
            raise ValidationError(
                {"wishlist": "The product is already in the wishlist."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(item).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        item = self.get_object()
        serializer = self.get_serializer(
            item,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        requested_product = serializer.validated_data.get(
            "product",
            item.product,
        )
        if requested_product.id != item.product_id:
            raise ValidationError(
                {"product": "A wishlist item cannot move to another product."}
            )
        serializer.save()
        return Response({"status": "success", "data": serializer.data})


class RecentlyViewedViewSet(
    SuccessEnvelopeMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    GenericViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = RecentlyViewedSerializer
    queryset = RecentlyViewed.objects.none()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        return (
            RecentlyViewed.objects.filter(user=self.request.user)
            .select_related("product__category", "product__brand")
            .prefetch_related("product__images", "product__variants")
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            view, created = RecentlyViewed.objects.update_or_create(
                user=request.user,
                product=serializer.validated_data["product"],
                defaults={},
            )
            if not created:
                from django.db.models import F

                RecentlyViewed.objects.filter(pk=view.pk).update(
                    view_count=F("view_count") + 1
                )
            stale_ids = list(
                RecentlyViewed.objects.filter(user=request.user)
                .order_by("-viewed_at")
                .values_list("id", flat=True)[50:]
            )
            if stale_ids:
                RecentlyViewed.objects.filter(id__in=stale_ids).delete()
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(view).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )
