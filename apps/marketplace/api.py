from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet, ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.models import SellerProfile, User
from apps.accounts.permissions import (
    IsAdmin,
    IsCustomer,
    IsSeller,
    IsSellerOrAdmin,
    IsUnrestrictedAdmin,
)
from apps.accounts.seller_onboarding import SellerApplicationSerializer
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.products.serializers import PublicProductDetailSerializer
from apps.products.views import PublicProductViewSet
from apps.promotions.models import Coupon, Promotion
from apps.storefront.currency import get_store_currency

from . import models
from . import serializers as forms
from .policies import business_settings, require_feature
from .wallets import redeem_points, wallet_change


class EnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def paginate_queryset(self, queryset):
        if hasattr(queryset, "ordered") and not queryset.ordered:
            queryset = queryset.order_by("-pk")
        return super().paginate_queryset(queryset)

    def finalize_response(self, request, response, *args, **kwargs):
        if (
            isinstance(response, Response)
            and 200 <= response.status_code < 300
            and response.status_code != 204
        ):
            if (
                not isinstance(response.data, dict)
                or response.data.get("status") != "success"
            ):
                response.data = {"status": "success", "data": response.data}
        return super().finalize_response(request, response, *args, **kwargs)


class AdminResource(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    filter_backends = (SearchFilter, OrderingFilter)
    ordering_fields = ("created_at", "updated_at")

    def perform_destroy(self, instance):
        from django.db.models.deletion import ProtectedError

        try:
            instance.delete()
        except ProtectedError as error:
            raise ValidationError(
                "This record has transaction history. Deactivate it instead "
                "of deleting it."
            ) from error


class BroadcastViewSet(AdminResource):
    @action(detail=True, methods=("post",))
    def retry(self, request, pk=None, **kwargs):
        if not IsUnrestrictedAdmin().has_permission(request, self):
            raise PermissionDenied("Unrestricted administrator access is required.")
        from .campaign_delivery import retry_campaign
        return Response({"queued": retry_campaign(self.get_object())})

    serializer_class = forms.BroadcastSerializer
    queryset = models.Broadcast.objects.all()
    search_fields = ("subject", "body")

    @action(detail=False, methods=("post",), url_path="multi-channel")
    @transaction.atomic
    def multi_channel(self, request, **kwargs):
        if not IsUnrestrictedAdmin().has_permission(request, self):
            raise PermissionDenied(
                "Campaign targeting requires unrestricted administrator access."
            )
        channels = request.data.get("channels")
        if (
            not isinstance(channels, list)
            or not channels
            or len(channels) > 5
            or any(
                channel not in {"push", "in_app", "sms", "email", "whatsapp"}
                for channel in channels
            )
        ):
            raise ValidationError("Choose one or more supported delivery channels.")
        data = {key: value for key, value in request.data.items() if key != "channels"}
        results = []
        for channel in dict.fromkeys(channels):
            form = self.get_serializer(data={**data, "channel": channel})
            form.is_valid(raise_exception=True)
            form.save()
            results.append(form.data)
        return Response({"campaigns": results}, status=201)

    def perform_create(self, serializer):
        if not IsUnrestrictedAdmin().has_permission(self.request, self):
            raise PermissionDenied(
                "Campaign targeting requires unrestricted administrator access."
            )
        serializer.save()

    @action(detail=False, methods=("post",), url_path="queue-due")
    def queue_due(self, request, **kwargs):
        from .notifications import process_broadcasts

        return Response({"queued": process_broadcasts()})


class BusinessView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = forms.BusinessSettingsSerializer

    def get(self, request):
        return Response(self.get_serializer(business_settings()).data)

    def patch(self, request):
        with transaction.atomic():
            instance = models.BusinessSettings.objects.select_for_update().get(
                pk=business_settings().pk
            )
            serializer = self.get_serializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(serializer.data)


class PublicBusinessView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = forms.BusinessSettingsSerializer

    def get(self, request):
        data = self.get_serializer(business_settings()).data
        for name in (
            "minimum_withdrawal",
            "inhouse_seller",
        ):
            data.pop(name, None)
        data["customer_tax_identifier_types"] = list(
            data.get("customer_tax_identifier_types", ["gstin", "vat"])
        )
        return Response(data, headers={"Cache-Control": "no-store"})


class ContentAdminViewSet(AdminResource):
    serializer_class = forms.ContentPageSerializer
    queryset = models.ContentPage.objects.all()
    search_fields = ("title", "slug", "category")


@cached_read(list="content_list", retrieve="content_detail")
class ContentViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get_serializer_class(self):
        from .editorial import PublicContentSerializer

        return PublicContentSerializer

    lookup_field = "slug"
    filter_backends = (SearchFilter,)
    search_fields = ("title", "excerpt", "body")

    def get_queryset(self):
        qs = (
            models.ContentPage.objects.filter(published=True)
            .filter(Q(blog_category__isnull=True) | Q(blog_category__is_active=True))
            .prefetch_related("translations")
            .filter(Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()))
            .order_by("position", "-publish_at", "-created_at")
        )
        if not business_settings().blog_enabled:
            qs = qs.exclude(kind="blog")
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(blog_category__slug=category)
        kind = self.request.query_params.get("kind")
        return qs.filter(kind=kind) if kind else qs

    @action(detail=True, methods=("post",))
    def visit(self, request, slug=None, **kwargs):
        from django.db.models import F

        page = self.get_object()
        models.ContentPage.objects.filter(pk=page.pk).update(
            click_count=F("click_count") + 1
        )
        return Response(status=204)


class StoreSettingsView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSeller,)
    serializer_class = forms.StoreSettingsSerializer

    def get(self, request):
        return Response(
            self.get_serializer(
                models.StoreSettings.objects.get_or_create(seller=request.user)[0]
            ).data
        )

    def patch(self, request):
        instance, _ = models.StoreSettings.objects.get_or_create(seller=request.user)
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


@cached_read(list="stores_list", retrieve="store_detail")
class StoreViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    lookup_field = "store_slug"
    queryset = SellerProfile.objects.filter(kyc_status="approved", user__is_active=True)
    serializer_class = forms.StoreSettingsSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        config = business_settings()
        return (
            qs.filter(user_id=config.inhouse_seller_id)
            if config.business_model == "single"
            else qs
        )

    @action(detail=True, methods=("get",))
    def products(self, request, store_slug=None, **kwargs):
        profile = self.get_object()
        page = self.paginate_queryset(
            PublicProductViewSet.queryset.filter(seller_id=profile.user_id)
        )
        return self.get_paginated_response(
            PublicProductDetailSerializer(
                page, many=True, context={"request": request}
            ).data
        )

    def list(self, request, **kwargs):
        qs = self.get_queryset()
        config = business_settings()
        if config.business_model == "single":
            qs = qs.filter(user_id=config.inhouse_seller_id)
        page = self.paginate_queryset(qs)
        data = [
            {
                "id": str(p.user_id),
                "name": p.store_name,
                "slug": p.store_slug,
                "description": p.description,
            }
            for p in page
        ]
        return self.get_paginated_response(data)

    def retrieve(self, request, *args, **kwargs):
        profile = self.get_object()
        store, _ = models.StoreSettings.objects.get_or_create(seller=profile.user)
        data = forms.StoreSettingsSerializer(store).data
        data.update(
            {
                "seller": str(profile.user_id),
                "name": profile.store_name,
                "slug": profile.store_slug,
                "description": profile.description,
                "followers": profile.user.store_followers.count(),
            }
        )
        if not business_settings().seller_storefront_enabled:
            data["storefront"] = {}
        ids = data.get("storefront", {}).get("featured_product_ids", [])
        data["featured_products"] = PublicProductDetailSerializer(
            PublicProductViewSet.queryset.filter(seller_id=profile.user_id, pk__in=ids),
            many=True,
            context={"request": request},
        ).data
        return Response(data)


class WalletView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsCustomer,)
    serializer_class = forms.WalletSerializer

    def get(self, request):
        require_feature("wallet_enabled")
        wallet, _ = models.Wallet.objects.get_or_create(
            user=request.user, currency=get_store_currency()
        )
        return Response(
            {
                **self.get_serializer(wallet).data,
                "entries": forms.WalletEntrySerializer(
                    wallet.entries.order_by("-created_at")[:100], many=True
                ).data,
            }
        )


class WalletRedeemView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsCustomer,)
    serializer_class = forms.PointRedemptionSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = redeem_points(
            user=request.user,
            points=serializer.validated_data["points"],
            reference=serializer.validated_data["idempotency_key"],
        )
        return Response(forms.WalletEntrySerializer(entry).data)


class AdminWalletViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    queryset = models.Wallet.objects.select_related("user").all()
    serializer_class = forms.WalletSerializer
    filter_backends = (SearchFilter,)
    search_fields = ("user__email",)

    @action(
        detail=False,
        methods=("post",),
        serializer_class=forms.WalletAdjustmentSerializer,
    )
    def adjust(self, request, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        entry = wallet_change(
            user=data["user"],
            currency=get_store_currency(),
            amount=data["amount"],
            kind="adjustment",
            reference=f"adjust-{request.user.id}-{data['idempotency_key']}",
            reason=data["reason"],
            actor=request.user,
        )
        return Response(forms.WalletEntrySerializer(entry).data)

    @action(detail=True, methods=("get",))
    def history(self, request, pk=None, **kwargs):
        wallet = self.get_object()
        page = self.paginate_queryset(wallet.entries.order_by("-created_at"))
        return self.get_paginated_response(
            forms.WalletEntrySerializer(page, many=True).data
        )


class CustomerListsView(EnvelopeMixin, GenericViewSet):
    permission_classes = (IsCustomer,)
    serializer_class = forms.CustomerProductSerializer

    @action(detail=False, methods=("get", "post", "delete"))
    def compare(self, request, **kwargs):
        require_feature("compare_enabled")
        if request.method != "GET":
            serializer = forms.CustomerProductSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            product = serializer.validated_data["product"]
            with transaction.atomic():
                User.objects.select_for_update().get(pk=request.user.pk)
                items = models.CompareItem.objects.filter(customer=request.user)
                if request.method == "DELETE":
                    items.filter(product=product).delete()
                else:
                    if (
                        items.count() >= 4
                        and not items.filter(product=product).exists()
                    ):
                        raise ValidationError("Compare up to four products at a time.")
                    models.CompareItem.objects.get_or_create(
                        customer=request.user, product=product
                    )
        products = PublicProductViewSet.queryset.filter(
            compareitem__customer=request.user
        )
        return Response(
            PublicProductDetailSerializer(
                products, many=True, context={"request": request}
            ).data
        )

    @action(detail=False, methods=("get", "post", "delete"))
    def follows(self, request, **kwargs):
        require_feature("store_follow_enabled")
        if request.method != "GET":
            serializer = forms.CustomerSellerSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            seller = serializer.validated_data["seller"]
            if request.method == "DELETE":
                models.StoreFollow.objects.filter(
                    customer=request.user, seller=seller
                ).delete()
            else:
                models.StoreFollow.objects.get_or_create(
                    customer=request.user, seller=seller
                )
        return Response(
            list(
                models.StoreFollow.objects.filter(customer=request.user).values(
                    "id",
                    "seller",
                    "seller__seller_profile__store_name",
                    "seller__seller_profile__store_slug",
                )
            )
        )

    @action(detail=False, methods=("get", "post", "delete"))
    def restock(self, request, **kwargs):
        require_feature("restock_alerts_enabled")
        if request.method != "GET":
            serializer = forms.CustomerVariantSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            variant = serializer.validated_data["variant"]
            if request.method == "DELETE":
                models.RestockSubscription.objects.filter(
                    customer=request.user, variant=variant
                ).delete()
            else:
                models.RestockSubscription.objects.update_or_create(
                    customer=request.user,
                    variant=variant,
                    defaults={"notified_at": None},
                )
        return Response(
            list(
                models.RestockSubscription.objects.filter(customer=request.user).values(
                    "id", "variant", "variant__product__name", "notified_at"
                )
            )
        )


class ConversationViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAuthenticated,)
    serializer_class = forms.ConversationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return models.Conversation.objects.none()
        return models.Conversation.objects.filter(
            Q(customer=self.request.user) | Q(seller=self.request.user)
        ).select_related("customer", "seller")

    @action(
        detail=False, methods=("post",), serializer_class=forms.CustomerSellerSerializer
    )
    def start(self, request, **kwargs):
        require_feature("chat_enabled")
        if not IsCustomer().has_permission(request, self):
            raise PermissionDenied("A customer account is required.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        seller = serializer.validated_data["seller"]
        if seller.id == request.user.id:
            raise ValidationError("Choose another store.")
        conversation, _ = models.Conversation.objects.get_or_create(
            customer=request.user, seller=seller
        )
        return Response(forms.ConversationSerializer(conversation).data)

    @action(
        detail=True, methods=("get", "post"), serializer_class=forms.MessageSerializer
    )
    def messages(self, request, pk=None, **kwargs):
        require_feature("chat_enabled")
        conversation = self.get_object()
        if request.method == "POST":
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(conversation=conversation, sender=request.user)
            conversation.save(update_fields=("updated_at",))
        conversation.messages.exclude(sender=request.user).filter(
            read_at__isnull=True
        ).update(read_at=timezone.now())
        page = self.paginate_queryset(
            conversation.messages.select_related("sender").order_by("-created_at")
        )
        return self.get_paginated_response(
            forms.MessageSerializer(page, many=True).data
        )


class CouponAdminViewSet(AdminResource):
    serializer_class = forms.CouponSerializer
    queryset = Coupon.objects.prefetch_related("products").all()
    search_fields = ("name", "code")


class SellerCouponViewSet(CouponAdminViewSet):
    permission_classes = (IsSeller,)
    serializer_class = forms.SellerCouponSerializer

    def get_queryset(self):
        return super().get_queryset().filter(seller=self.request.user)

    def perform_create(self, serializer):
        serializer.save(seller=self.request.user)


class PromotionAdminViewSet(AdminResource):
    serializer_class = forms.PromotionSerializer
    queryset = Promotion.objects.prefetch_related("products", "categories", "sellers")
    search_fields = ("name",)

    def perform_update(self, serializer):
        if hasattr(serializer.instance, "gift_campaign"):
            raise ValidationError("Edit this discount through its gift campaign page.")
        super().perform_update(serializer)

    @action(detail=True, methods=("post",))
    def approve(self, request, pk=None, **kwargs):
        offer = self.get_object()
        if offer.owner_id and any(
            product.seller_id != offer.owner_id or product.status != "approved"
            for product in offer.products.all()
        ):
            raise ValidationError(
                "The offer contains unavailable or unrelated products."
            )
        offer.approval_status = "approved"
        offer.review_note = "Approved by administrator"
        offer.save(update_fields=("approval_status", "review_note", "updated_at"))
        return Response(self.get_serializer(offer).data)

    @action(detail=True, methods=("post",))
    def reject(self, request, pk=None, **kwargs):
        offer = self.get_object()
        offer.approval_status = "rejected"
        offer.review_note = "Rejected by administrator"
        offer.save(update_fields=("approval_status", "review_note", "updated_at"))
        return Response(self.get_serializer(offer).data)


class WholesaleAdminViewSet(AdminResource):
    serializer_class = forms.WholesalePriceSerializer
    queryset = models.WholesalePrice.objects.select_related("variant__product")


class SellerWholesaleViewSet(WholesaleAdminViewSet):
    permission_classes = (IsSeller,)

    def get_queryset(self):
        return super().get_queryset().filter(variant__product__seller=self.request.user)

    def perform_create(self, serializer):
        require_feature("wholesale_enabled")
        if (
            serializer.validated_data["variant"].product.seller_id
            != self.request.user.id
        ):
            raise PermissionDenied("Choose your own product variant.")
        serializer.save()

    def perform_update(self, serializer):
        require_feature("wholesale_enabled")
        variant = serializer.validated_data.get("variant", serializer.instance.variant)
        if variant.product.seller_id != self.request.user.id:
            raise PermissionDenied("Choose your own product variant.")
        serializer.save()


class WithdrawalMethodViewSet(AdminResource):
    serializer_class = forms.WithdrawalMethodSerializer
    queryset = models.WithdrawalMethod.objects.all()


class OfflineMethodViewSet(AdminResource):
    serializer_class = forms.OfflineMethodSerializer
    queryset = models.OfflinePaymentMethod.objects.all()


class TopUpViewSet(EnvelopeMixin, mixins.CreateModelMixin, ReadOnlyModelViewSet):
    permission_classes = (IsCustomer,)
    serializer_class = forms.TopUpSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return models.WalletTopUp.objects.none()
        return models.WalletTopUp.objects.filter(user=self.request.user).select_related(
            "provider", "user"
        )

    def create(self, request, **kwargs):
        from .funding import start_topup

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        topup = start_topup(user=request.user, **serializer.validated_data)
        return Response(self.get_serializer(topup).data, status=201)

    @action(detail=True, methods=("post",))
    def verify(self, request, pk=None, **kwargs):
        from .funding import verify_topup

        topup = verify_topup(self.get_object())
        return Response(self.get_serializer(topup).data)


class PosViewSet(EnvelopeMixin, mixins.CreateModelMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = forms.PosSaleSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return models.PosSale.objects.none()
        qs = models.PosSale.objects.select_related("order")
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(warehouse__seller=self.request.user)
        )

    def create(self, request, **kwargs):
        from apps.carts.services.cart import CartError
        from apps.checkout.services.quote import CheckoutError
        from apps.inventory.services.stock import InventoryError
        from apps.orders.services.creation import OrderCreationError

        from .pos import create_pos_sale

        serializer = forms.PosCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sale = create_pos_sale(operator=request.user, **serializer.validated_data)
        except IntegrityError as error:
            raise ValidationError(
                "This sale or receipt is already recorded. Refresh before retrying."
            ) from error
        except (CartError, CheckoutError, OrderCreationError, InventoryError) as error:
            raise ValidationError(str(error)) from error
        return Response(self.get_serializer(sale).data, status=201)


class SellerWithdrawalViewSet(
    EnvelopeMixin, mixins.CreateModelMixin, ReadOnlyModelViewSet
):
    permission_classes = (IsSeller,)
    serializer_class = forms.WithdrawalSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return models.WithdrawalRequest.objects.none()
        return models.WithdrawalRequest.objects.filter(seller=self.request.user)

    def create(self, request, **kwargs):
        from .withdrawals import request_withdrawal

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = request_withdrawal(
            seller=request.user, **serializer.validated_data
        )
        return Response(self.get_serializer(withdrawal).data, status=201)

    @action(detail=False, methods=("get",))
    def methods(self, request, **kwargs):
        return Response(
            forms.WithdrawalMethodSerializer(
                models.WithdrawalMethod.objects.filter(is_active=True), many=True
            ).data
        )


class WithdrawalReviewSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=("approved", "paid", "rejected"))
    note = serializers.CharField(max_length=500, min_length=3)
    payment_reference = serializers.CharField(
        max_length=128, required=False, default=""
    )


class AdminWithdrawalViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = forms.WithdrawalSerializer
    queryset = models.WithdrawalRequest.objects.select_related(
        "seller", "method", "settlement"
    )

    @action(detail=True, methods=("post",), serializer_class=WithdrawalReviewSerializer)
    def review(self, request, pk=None, **kwargs):
        from .withdrawals import review_withdrawal

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = review_withdrawal(
            withdrawal=self.get_object(),
            actor=request.user,
            **serializer.validated_data,
        )
        return Response(forms.WithdrawalSerializer(withdrawal).data)


class SellerApplyView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsCustomer,)
    serializer_class = SellerApplicationSerializer

    def post(self, request):
        from django.contrib.auth.models import Group

        config = business_settings()
        if not config.seller_registration_enabled or config.business_model != "multi":
            raise ValidationError("New seller registration is currently closed.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.id)
            if SellerProfile.objects.filter(user=request.user).exists():
                raise ValidationError("Your seller profile already exists.")
            from apps.accounts.seller_onboarding import create_profile_with_slug

            profile = create_profile_with_slug(
                user=request.user, **serializer.validated_data
            )
            request.user.groups.add(Group.objects.get_or_create(name="seller")[0])
        return Response(
            {
                "message": (
                    "Seller profile created. Complete your KYC in the seller workspace."
                ),
                "store_slug": profile.store_slug,
            },
            status=201,
        )


class OfflinePublicView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = forms.OfflineMethodSerializer

    def get(self, request):
        qs = (
            models.OfflinePaymentMethod.objects.filter(is_active=True)
            if business_settings().offline_payment_enabled
            else models.OfflinePaymentMethod.objects.none()
        )
        return Response(self.get_serializer(qs, many=True).data)


class ChoicesView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = forms.CustomerProductSerializer

    def get(self, request):
        from apps.inventory.models import Warehouse
        from apps.products.models import ProductVariant

        kind = request.query_params.get("kind", "variant")
        search = request.query_params.get("search", "")[:100]
        admin = IsAdmin().has_permission(request, self)
        seller = IsSeller().has_permission(request, self)
        if kind == "product":
            from apps.products.models import Product

            qs = Product.objects.filter(seller__is_active=True).filter(
                Q(name__icontains=search) | Q(slug__icontains=search)
            )
            if not admin:
                qs = (
                    qs.filter(seller=request.user)
                    if seller
                    else qs.filter(status="approved")
                )
            if request.query_params.get("editable") == "true":
                qs = qs.filter(status__in=("draft", "rejected"))
            if request.query_params.get("approved") == "true":
                qs = qs.filter(status=Product.Status.APPROVED)
            selected = request.query_params.get("selected")
            if selected:
                from uuid import UUID

                ids = selected.split(",")
                try:
                    if len(ids) > 100:
                        raise ValueError
                    for value in ids:
                        UUID(value)
                except (ValueError, TypeError, AttributeError):
                    raise ValidationError(
                        {"selected": "Choose up to 100 valid product IDs."}
                    ) from None
                qs = qs.filter(pk__in=ids)
            result = [
                {"value": str(item.id), "label": item.name}
                for item in qs.order_by("name", "pk")[: 100 if selected else 50]
            ]
        elif kind == "warehouse":
            qs = Warehouse.objects.filter(is_active=True).filter(
                Q(name__icontains=search) | Q(code__icontains=search)
            )
            if not admin:
                qs = qs.filter(seller=request.user) if seller else qs.none()
            result = [
                {"value": str(item.id), "label": f"{item.name} ({item.code})"}
                for item in qs[:50]
            ]
        elif kind == "digital_order_item":
            from apps.orders.models import OrderItem

            qs = OrderItem.objects.filter(
                variant__requires_shipping=False
            ).select_related("seller_order__order", "variant")
            if not admin:
                qs = (
                    qs.filter(seller_order__seller=request.user)
                    if seller
                    else qs.none()
                )
            result = [
                {
                    "value": str(item.pk),
                    "label": (
                        f"{item.seller_order.order.order_number} · "
                        f"{item.variant_snapshot.get('sku', '')}"
                    ),
                }
                for item in qs[:50]
            ]
        elif kind == "category":
            from apps.catalogue.models import Category

            qs = Category.objects.filter(
                is_active=True, name__icontains=search
            ).order_by("name", "id")
            result = [{"value": str(item.pk), "label": item.name} for item in qs[:100]]
        elif kind == "customer":
            qs = User.objects.filter(is_active=True, groups__name="customer").filter(
                Q(email__icontains=search) | Q(first_name__icontains=search)
            )
            if not admin:
                qs = (
                    qs.filter(orders__seller_orders__seller=request.user).distinct()
                    if seller
                    else qs.none()
                )
            result = [{"value": str(item.id), "label": item.email} for item in qs[:50]]
        elif kind == "seller":
            qs = SellerProfile.objects.filter(
                user__is_active=True, kyc_status="approved"
            ).filter(Q(store_name__icontains=search) | Q(user__email__icontains=search))
            result = [
                {"value": str(item.user_id), "label": item.store_name}
                for item in qs[:50]
            ]
        else:
            qs = (
                ProductVariant.objects.filter(
                    is_active=True, product__status="approved"
                )
                .filter(
                    Q(sku__icontains=search)
                    | Q(barcode__icontains=search)
                    | Q(product__name__icontains=search)
                )
                .select_related("product")
            )
            if seller and not admin:
                qs = qs.filter(product__seller=request.user)
            result = [
                {
                    "value": str(item.id),
                    "label": f"{item.product.name} — {item.title or item.sku}",
                    "price": str(item.selling_price),
                    "product": str(item.product_id),
                }
                for item in qs[:50]
            ]
        return Response(result)


class OfflineSubmissionViewSet(
    EnvelopeMixin, mixins.CreateModelMixin, ReadOnlyModelViewSet
):
    permission_classes = (IsCustomer,)
    serializer_class = forms.OfflineSubmissionSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return models.OfflinePaymentSubmission.objects.none()
        return models.OfflinePaymentSubmission.objects.filter(
            order__user=self.request.user
        )

    def perform_create(self, serializer):
        require_feature("offline_payment_enabled")
        data = serializer.validated_data
        order = data["order"]
        if order.user_id != self.request.user.id:
            raise PermissionDenied("Choose your own order.")
        if (
            order.payment_method != "offline"
            or order.status != "payment_pending"
            or not data["method"].is_active
        ):
            raise ValidationError(
                "Choose an active payment method and an unpaid offline order."
            )
        serializer.save()


class OfflineReviewSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=("approved", "rejected"))
    note = serializers.CharField(min_length=3, max_length=500)


class OfflineAdminViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = forms.OfflineSubmissionSerializer
    queryset = models.OfflinePaymentSubmission.objects.select_related("order", "method")

    @action(detail=True, methods=("post",), serializer_class=OfflineReviewSerializer)
    def review(self, request, pk=None, **kwargs):
        from .offline import review_offline

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        submission = review_offline(
            submission=self.get_object(),
            actor=request.user,
            **serializer.validated_data,
        )
        return Response(forms.OfflineSubmissionSerializer(submission).data)
