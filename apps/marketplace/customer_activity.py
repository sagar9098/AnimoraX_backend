from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import mixins
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from apps.accounts.models import User
from apps.accounts.permissions import IsCustomer
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.products.serializers import PublicProductDetailSerializer
from apps.products.views import PublicProductViewSet
from apps.storefront.models import RecentlyViewed

from .api import EnvelopeMixin
from .models import CustomerSearchActivity


def record_search(customer, query):
    if not customer.is_authenticated or not customer.is_active or not query:
        return
    with transaction.atomic():
        User.objects.select_for_update().get(pk=customer.pk)
        row, created = CustomerSearchActivity.objects.get_or_create(
            customer=customer,
            query=query[:160].casefold(),
            defaults={"last_searched_at": timezone.now()},
        )
        if not created:
            CustomerSearchActivity.objects.filter(pk=row.pk).update(
                search_count=F("search_count") + 1, last_searched_at=timezone.now()
            )
        old = list(
            CustomerSearchActivity.objects.filter(customer=customer).values_list(
                "pk", flat=True
            )[100:]
        )
        CustomerSearchActivity.objects.filter(pk__in=old).delete()


class SearchActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerSearchActivity
        exclude = ("customer",)
        read_only_fields = ("query", "search_count", "last_searched_at")


class SearchActivityViewSet(
    EnvelopeMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, GenericViewSet
):
    permission_classes = (IsCustomer,)
    serializer_class = SearchActivitySerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return CustomerSearchActivity.objects.none()
        return CustomerSearchActivity.objects.filter(customer=self.request.user)


@cached_read(get="personal_recommendations")
class PersonalRecommendationsView(EnvelopeMixin, APIView):
    permission_classes = (IsCustomer,)
    serializer_class = PublicProductDetailSerializer

    def get(self, request):
        categories = list(
            RecentlyViewed.objects.filter(user=request.user).values_list(
                "product__category_id", flat=True
            )[:20]
        )
        searches = list(
            CustomerSearchActivity.objects.filter(customer=request.user).values_list(
                "query", flat=True
            )[:5]
        )
        match = Q(category_id__in=categories)
        for query in searches:
            match |= Q(name__icontains=query)
        qs = PublicProductViewSet.queryset.filter(match).distinct()
        from .policies import business_settings

        config = business_settings()
        if config.business_model == "single":
            qs = qs.filter(seller_id=config.inhouse_seller_id)
        return Response(
            PublicProductDetailSerializer(
                qs[:12], many=True, context={"request": request}
            ).data
        )
