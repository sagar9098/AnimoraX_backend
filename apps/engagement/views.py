import uuid

from django.contrib.auth import get_user_model
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import (
    IsAdmin,
    IsCustomer,
    IsSupportAgentOrAdmin,
)
from apps.catalogue.pagination import CataloguePageNumberPagination

from .models import (
    ModerationStatus,
    Notification,
    NotificationTemplate,
    ProductReview,
    SellerReview,
    SupportTicket,
)
from .serializers import (
    ModerationSerializer,
    NotificationDispatchSerializer,
    NotificationSerializer,
    NotificationTemplateSerializer,
    ProductReviewCreateSerializer,
    ProductReviewSerializer,
    PublicProductReviewSerializer,
    PublicSellerReviewSerializer,
    SellerReviewCreateSerializer,
    SellerReviewSerializer,
    SupportMessageCreateSerializer,
    SupportTicketCreateSerializer,
    SupportTicketSerializer,
    SupportTicketUpdateSerializer,
)
from .services import (
    EngagementError,
    add_ticket_message,
    create_product_review,
    create_seller_review,
    create_ticket,
    dispatch_template,
    mark_notification_read,
    moderate_review,
    update_ticket,
)

User = get_user_model()


def _raise_engagement(error):
    raise ValidationError({"engagement": str(error)}) from error


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data}
        )


def _uuid_filter(request, name):
    value = request.query_params.get(name)
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as error:
        raise ValidationError({name: "Must be a valid UUID."}) from error


class PublicProductReviewViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    serializer_class = PublicProductReviewSerializer
    queryset = (
        ProductReview.objects.filter(status=ModerationStatus.APPROVED)
        .select_related("customer")
        .prefetch_related("media")
    )

    def get_queryset(self):
        queryset = super().get_queryset().order_by("-created_at", "id")
        product_id = _uuid_filter(self.request, "product")
        return queryset.filter(product_id=product_id) if product_id else queryset


class PublicSellerReviewViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    serializer_class = PublicSellerReviewSerializer
    queryset = SellerReview.objects.filter(
        status=ModerationStatus.APPROVED
    ).select_related("customer")

    def get_queryset(self):
        queryset = super().get_queryset().order_by("-created_at", "id")
        seller_id = _uuid_filter(self.request, "seller")
        return queryset.filter(seller_id=seller_id) if seller_id else queryset


class CustomerProductReviewViewSet(
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = ProductReviewSerializer
    queryset = ProductReview.objects.none()

    def get_queryset(self):
        return ProductReview.objects.filter(customer=self.request.user).select_related(
            "customer", "product", "order_item"
        )

    def create(self, request, *args, **kwargs):
        serializer = ProductReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            review = create_product_review(
                customer=request.user, **serializer.validated_data
            )
        except EngagementError as error:
            _raise_engagement(error)
        return Response(
            {"status": "success", "data": self.get_serializer(review).data},
            status=status.HTTP_201_CREATED,
        )


class CustomerSellerReviewViewSet(
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = SellerReviewSerializer
    queryset = SellerReview.objects.none()

    def get_queryset(self):
        return SellerReview.objects.filter(customer=self.request.user).select_related(
            "customer", "seller", "seller_order"
        )

    def create(self, request, *args, **kwargs):
        serializer = SellerReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            review = create_seller_review(
                customer=request.user, **serializer.validated_data
            )
        except EngagementError as error:
            _raise_engagement(error)
        return Response(
            {"status": "success", "data": self.get_serializer(review).data},
            status=status.HTTP_201_CREATED,
        )


class ModerationActionsMixin:
    def _moderate(self, request, approve):
        serializer = ModerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            review = moderate_review(
                review=self.get_object(),
                approve=approve,
                actor=request.user,
                **serializer.validated_data,
            )
        except EngagementError as error:
            _raise_engagement(error)
        return Response({"status": "success", "data": self.get_serializer(review).data})

    @action(detail=True, methods=("post",))
    def approve(self, request, pk=None, **kwargs):
        return self._moderate(request, True)

    @action(detail=True, methods=("post",))
    def reject(self, request, pk=None, **kwargs):
        return self._moderate(request, False)


class AdminProductReviewViewSet(
    ModerationActionsMixin, SuccessEnvelopeMixin, ReadOnlyModelViewSet
):
    permission_classes = (IsAdmin,)
    serializer_class = ProductReviewSerializer
    queryset = ProductReview.objects.select_related("customer", "product", "order_item")


class AdminSellerReviewViewSet(
    ModerationActionsMixin, SuccessEnvelopeMixin, ReadOnlyModelViewSet
):
    permission_classes = (IsAdmin,)
    serializer_class = SellerReviewSerializer
    queryset = SellerReview.objects.select_related("customer", "seller", "seller_order")


class NotificationViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAuthenticated,)
    serializer_class = NotificationSerializer
    queryset = Notification.objects.none()

    def get_queryset(self):
        queryset = Notification.objects.filter(user=self.request.user).select_related(
            "template"
        )
        if self.request.query_params.get("channel") == "in_app":
            queryset = queryset.filter(
                channel="in_app", status=Notification.Status.SENT
            )
        return queryset

    @action(detail=True, methods=("post",), url_path="mark-read")
    def mark_read(self, request, pk=None, **kwargs):
        notification = mark_notification_read(notification=self.get_object())
        return Response(
            {"status": "success", "data": self.get_serializer(notification).data}
        )


class AdminNotificationTemplateViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = NotificationTemplateSerializer
    queryset = NotificationTemplate.objects.order_by("code", "channel")

    @action(detail=False, methods=("post",), url_path="dispatch")
    def send_notifications(self, request, **kwargs):
        serializer = NotificationDispatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = User.objects.get(pk=serializer.validated_data["user"])
            notifications = dispatch_template(
                user=user,
                template_code=serializer.validated_data["template_code"],
                context=serializer.validated_data["context"],
            )
        except User.DoesNotExist as error:
            raise NotFound("User does not exist.") from error
        except EngagementError as error:
            _raise_engagement(error)
        return Response(
            {
                "status": "success",
                "data": NotificationSerializer(notifications, many=True).data,
            },
            status=status.HTTP_201_CREATED,
        )


class CustomerSupportTicketViewSet(
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = SupportTicketSerializer
    queryset = SupportTicket.objects.none()

    def get_queryset(self):
        return SupportTicket.objects.filter(customer=self.request.user).select_related(
            "order", "assigned_to"
        )

    def create(self, request, *args, **kwargs):
        serializer = SupportTicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            ticket = create_ticket(customer=request.user, **serializer.validated_data)
        except EngagementError as error:
            _raise_engagement(error)
        return Response(
            {"status": "success", "data": self.get_serializer(ticket).data},
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=("post",))
    def messages(self, request, pk=None, **kwargs):
        serializer = SupportMessageCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            add_ticket_message(
                ticket=self.get_object(),
                actor=request.user,
                customer=True,
                **serializer.validated_data,
            )
        except EngagementError as error:
            _raise_engagement(error)
        ticket = self.get_queryset().get(pk=pk)
        return Response(
            {"status": "success", "data": self.get_serializer(ticket).data},
            status=status.HTTP_201_CREATED,
        )


class AgentSupportTicketViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSupportAgentOrAdmin,)
    serializer_class = SupportTicketSerializer
    queryset = SupportTicket.objects.select_related(
        "customer", "order", "assigned_to"
    ).prefetch_related("messages__author", "status_history__actor")

    @action(detail=True, methods=("post",))
    def messages(self, request, pk=None, **kwargs):
        serializer = SupportMessageCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            add_ticket_message(
                ticket=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except EngagementError as error:
            _raise_engagement(error)
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data},
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=("post",))
    def transition(self, request, pk=None, **kwargs):
        serializer = SupportTicketUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            ticket = update_ticket(
                ticket=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except EngagementError as error:
            _raise_engagement(error)
        return Response({"status": "success", "data": self.get_serializer(ticket).data})
