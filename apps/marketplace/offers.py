from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from apps.accounts.permissions import IsSeller
from apps.carts.services.pricing import active_promotions
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.products.serializers import PublicProductDetailSerializer
from apps.products.views import PublicProductViewSet
from apps.promotions.models import Promotion

from .api import EnvelopeMixin
from .policies import require_feature
from .serializers import PromotionSerializer


class ClearanceSerializer(PromotionSerializer):
    class Meta(PromotionSerializer.Meta):
        read_only_fields = (
            "owner",
            "kind",
            "approval_status",
            "review_note",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context["request"]
        owner = self.instance.owner if self.instance else request.user
        products = attrs.get(
            "products", self.instance.products.all() if self.instance else []
        )
        if (
            attrs.get("scope", getattr(self.instance, "scope", "product")) != "product"
            or not products
            or any(
                product.seller_id != owner.id or product.status != "approved"
                for product in products
            )
        ):
            raise ValidationError(
                "Choose approved products belonging to this store and product scope."
            )
        if attrs.get("categories") or attrs.get("sellers"):
            raise ValidationError(
                "Clearance offers cannot target another store or category."
            )
        return attrs


class SellerClearanceViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = ClearanceSerializer
    http_method_names = ("get", "post", "patch", "head", "options")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Promotion.objects.none()
        return Promotion.objects.filter(owner=self.request.user, kind="clearance")

    def perform_create(self, serializer):
        require_feature("clearance_enabled")
        serializer.save(
            owner=self.request.user,
            kind="clearance",
            scope="product",
            approval_status="pending",
        )

    def perform_update(self, serializer):
        require_feature("clearance_enabled")
        serializer.save(scope="product", approval_status="pending", review_note="")


class OfferFilterSerializer(serializers.Serializer):
    placement = serializers.ChoiceField(choices=("all", "home", "store"), default="all")
    seller = serializers.UUIDField(required=False)
    kind = serializers.ChoiceField(
        choices=("clearance", "flash", "featured"), default="clearance"
    )


@cached_read(get="offers")
class PublicOffersView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = OfferFilterSerializer

    def get(self, request):
        form = self.get_serializer(data=request.query_params)
        form.is_valid(raise_exception=True)
        rows = []
        for offer in active_promotions().filter(kind=form.validated_data["kind"])[:100]:
            placement = form.validated_data["placement"]
            if (
                placement == "home"
                and not offer.show_on_home
                or placement == "store"
                and not offer.show_on_store
            ):
                continue
            products = PublicProductViewSet().get_queryset()
            if form.validated_data.get("seller"):
                products = products.filter(seller_id=form.validated_data["seller"])
            if offer.scope == "product":
                products = products.filter(id__in=offer.products.values("id"))
            elif offer.scope == "category":
                products = products.filter(category__in=offer.categories.values("id"))
            elif offer.scope == "seller":
                products = products.filter(seller__in=offer.sellers.values("id"))
            selected = list(products[:24])
            if not selected:
                continue
            rows.append(
                {
                    "id": offer.id,
                    "name": offer.name,
                    "discount_type": offer.discount_type,
                    "value": offer.value,
                    "starts_at": offer.starts_at,
                    "ends_at": offer.ends_at,
                    "show_once": offer.show_once,
                    "products": PublicProductDetailSerializer(
                        selected, many=True, context={"request": request}
                    ).data,
                }
            )
        return Response(rows)
