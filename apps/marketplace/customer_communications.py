from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.engagement.models import ProductReview
from apps.engagement.serializers import (
    PublicProductReviewSerializer,
    public_reviewer_name,
)

from .api import AdminResource, EnvelopeMixin
from .models import NewsletterDelivery, NewsletterSubscriber, ReviewReply


class SubscriptionThrottle(SimpleRateThrottle):
    rate = "5/hour"
    scope = "newsletter_signup"

    def get_cache_key(self, request, view):
        return f"newsletter-signup:{self.get_ident(request)}"


class SubscribeSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    consent = serializers.BooleanField()

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError("Consent is required.")
        return value


class SubscriptionTokenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=2000)


def subscription_token(subscriber, purpose):
    return signing.dumps(
        {"id": str(subscriber.pk), "version": subscriber.token_version},
        salt=f"newsletter:{purpose}",
    )


class NewsletterView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (SubscriptionThrottle,)
    serializer_class = SubscribeSerializer

    @transaction.atomic
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        now = timezone.now()
        subscriber, _ = NewsletterSubscriber.objects.get_or_create(
            email=serializer.validated_data["email"].lower(),
            defaults={
                "consent_text": "I agree to receive store news and offers by email.",
                "consent_at": now,
            },
        )
        subscriber = NewsletterSubscriber.objects.select_for_update().get(
            pk=subscriber.pk
        )
        if subscriber.status != "subscribed" and (
            not subscriber.last_confirmation_at
            or subscriber.last_confirmation_at < now - timedelta(minutes=15)
        ):
            subscriber.consent_at = now
            subscriber.last_confirmation_at = now
            subscriber.save()
            origin = (settings.PUBLIC_SITE_URL or "http://localhost:3000").rstrip("/")
            token = subscription_token(subscriber, "confirm")
            link = f"{origin}/newsletter?token={token}&action=confirm"
            transaction.on_commit(
                lambda: send_mail(
                    "Confirm your subscription",
                    f"Confirm your subscription: {link}\n"
                    "If you did not request this, ignore this email.",
                    settings.DEFAULT_FROM_EMAIL,
                    [subscriber.email],
                )
            )
        return Response(
            {"message": "If confirmation is needed, check your email."}, status=202
        )


class NewsletterTokenView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (SubscriptionThrottle,)
    serializer_class = SubscriptionTokenSerializer
    purpose = "confirm"

    @transaction.atomic
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            data = signing.loads(
                serializer.validated_data["token"],
                salt=f"newsletter:{self.purpose}",
                max_age=259200 if self.purpose == "confirm" else None,
            )
            subscriber = NewsletterSubscriber.objects.select_for_update().get(
                pk=data["id"], token_version=data["version"]
            )
        except (
            signing.BadSignature,
            KeyError,
            ValueError,
            NewsletterSubscriber.DoesNotExist,
        ) as error:
            raise ValidationError(
                "This subscription link is invalid or expired."
            ) from error
        now = timezone.now()
        if self.purpose == "confirm":
            subscriber.status = "subscribed"
            subscriber.confirmed_at = now
            subscriber.unsubscribed_at = None
        else:
            subscriber.status = "unsubscribed"
            subscriber.unsubscribed_at = now
            subscriber.token_version += 1
        subscriber.save()
        return Response({"status": subscriber.status})


class SubscriberSerializer(serializers.ModelSerializer):
    class Meta:
        model = NewsletterSubscriber
        exclude = ("token_version",)
        read_only_fields = (
            "email",
            "status",
            "consent_text",
            "consent_at",
            "confirmed_at",
            "unsubscribed_at",
            "last_confirmation_at",
        )


class SubscribersAdminViewSet(AdminResource):
    queryset = NewsletterSubscriber.objects.all()
    serializer_class = SubscriberSerializer
    search_fields = ("email", "status")
    http_method_names = ("get", "post", "delete", "head", "options")

    def create(self, request, *args, **kwargs):
        raise ValidationError("Subscribers must give consent through the public form.")

    @action(detail=True, methods=("post",))
    def unsubscribe(self, request, pk=None, **kwargs):
        subscriber = self.get_object()
        subscriber.status = "unsubscribed"
        subscriber.unsubscribed_at = timezone.now()
        subscriber.token_version += 1
        subscriber.save()
        return Response(self.get_serializer(subscriber).data)


class NewsletterDeliverySerializer(serializers.ModelSerializer):
    subscriber_email = serializers.EmailField(source="subscriber.email", read_only=True)
    campaign_subject = serializers.CharField(source="broadcast.subject", read_only=True)

    class Meta:
        model = NewsletterDelivery
        fields = "__all__"


class NewsletterDeliveryAdminViewSet(AdminResource):
    serializer_class = NewsletterDeliverySerializer
    queryset = NewsletterDelivery.objects.select_related(
        "subscriber", "broadcast"
    ).order_by("-created_at", "-pk")
    http_method_names = ("get", "head", "options")
    search_fields = ("subscriber__email", "broadcast__subject", "status")


class ReplySerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = ReviewReply
        fields = (
            "id",
            "review",
            "author_name",
            "body",
            "is_public",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("review", "is_public")

    def get_author_name(self, reply) -> str:
        return public_reviewer_name(reply.author)


class StoreReviewViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = PublicProductReviewSerializer
    http_method_names = ("get", "head", "options")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ProductReview.objects.none()
        qs = (
            ProductReview.objects.filter(status="approved")
            .select_related("customer")
            .prefetch_related("media")
        )
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(product__seller=self.request.user)
        )


class ReviewRepliesViewSet(EnvelopeMixin, ModelViewSet):
    serializer_class = ReplySerializer
    permission_classes = (IsAuthenticated,)
    http_method_names = ("get", "post", "patch", "delete", "head", "options")

    def get_permissions(self):
        return (
            [AllowAny()]
            if self.action in {"list", "retrieve"}
            else super().get_permissions()
        )

    def review(self):
        review = get_object_or_404(
            ProductReview.objects.select_related("product"),
            pk=self.kwargs["review_id"],
            status="approved",
        )
        return review

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ReviewReply.objects.none()
        return ReviewReply.objects.filter(
            review=self.review(), is_public=True
        ).select_related("author")

    def authorize(self, review):
        if not IsAdmin().has_permission(
            self.request, self
        ) and self.request.user.pk not in {
            review.customer_id,
            review.product.seller_id,
        }:
            raise PermissionDenied(
                "Only this buyer, the product seller or an administrator may reply."
            )

    def perform_create(self, serializer):
        review = self.review()
        self.authorize(review)
        serializer.save(review=review, author=self.request.user)

    def perform_update(self, serializer):
        if (
            serializer.instance.author_id != self.request.user.pk
            and not IsAdmin().has_permission(self.request, self)
        ):
            raise PermissionDenied("You may edit only your own reply.")
        serializer.save()

    def perform_destroy(self, instance):
        if instance.author_id != self.request.user.pk and not IsAdmin().has_permission(
            self.request, self
        ):
            raise PermissionDenied("You may remove only your own reply.")
        instance.delete()
