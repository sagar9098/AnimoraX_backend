from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .models import SellerProfile
from .permissions import IsSuperAdmin
from .serializers import (
    AdminUserRoleUpdateSerializer,
    AdminUserSerializer,
    SellerKycReviewSerializer,
    SellerProfileSerializer,
)

User = get_user_model()


class AdminUserViewSet(ReadOnlyModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = AdminUserSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ("is_active", "is_staff", "is_superuser", "groups__name")
    search_fields = ("email", "first_name", "last_name", "mobile_number")
    ordering_fields = ("date_joined", "email", "last_login")
    ordering = ("-date_joined",)

    def get_queryset(self):
        return User.objects.prefetch_related("groups").all()

    @action(detail=True, methods=("post",), url_path="set-active")
    @transaction.atomic
    def set_active(self, request, *args, **kwargs):
        class ActiveSerializer(serializers.Serializer):
            is_active = serializers.BooleanField()

        form = ActiveSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = User.objects.select_for_update().get(pk=self.get_object().pk)
        if user.deleted_at:
            raise ValidationError("A deleted account cannot be reactivated.")
        if (
            user.pk == request.user.pk
            or user.is_superuser
            or user.is_staff
            or user.groups.filter(name="admin").exists()
        ):
            raise ValidationError(
                "Use the staff-access workflow for privileged accounts; you"
                " cannot block yourself."
            )
        user.is_active = form.validated_data["is_active"]
        user.save(update_fields=("is_active",))
        if not user.is_active:
            from rest_framework_simplejwt.token_blacklist.models import (
                BlacklistedToken,
                OutstandingToken,
            )

            tokens = OutstandingToken.objects.filter(
                user=user, expires_at__gt=timezone.now()
            )
            BlacklistedToken.objects.bulk_create(
                [BlacklistedToken(token=token) for token in tokens],
                ignore_conflicts=True,
                batch_size=500,
            )
        import logging

        logging.getLogger("security.accounts").info(
            "Account access changed actor=%s user=%s active=%s",
            request.user.pk,
            user.pk,
            user.is_active,
        )
        return Response({"status": "success", "data": self.get_serializer(user).data})

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data}
        )

    @action(detail=True, methods=("post",), url_path="set-roles")
    def set_roles(self, request, *args, **kwargs):
        user = self.get_object()
        serializer = AdminUserRoleUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user.pk)
            if user.deleted_at:
                raise ValidationError(
                    "Archived accounts cannot have their roles changed."
                )
            serializer.update_user(user)
        return Response(
            {"status": "success", "data": self.get_serializer(user).data},
            status=status.HTTP_200_OK,
        )


class AdminSellerProfileViewSet(ReadOnlyModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = SellerProfileSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ("kyc_status",)
    search_fields = ("store_name", "store_slug", "user__email", "legal_name")
    ordering_fields = ("submitted_at", "store_name", "updated_at")
    ordering = ("-submitted_at", "store_name")
    queryset = SellerProfile.objects.select_related("user", "reviewed_by").all()

    @action(detail=True, methods=("post",))
    def approve(self, request, *args, **kwargs):
        SellerKycReviewSerializer(data=request.data).is_valid(raise_exception=True)
        return self._review(request, SellerProfile.KycStatus.APPROVED, "")

    @action(detail=True, methods=("post",))
    def reject(self, request, *args, **kwargs):
        serializer = SellerKycReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data.get("reason", "").strip()
        if not reason:
            raise ValidationError({"reason": "A rejection reason is required."})
        return self._review(request, SellerProfile.KycStatus.REJECTED, reason)

    def _review(self, request, status_value, reason):
        with transaction.atomic():
            profile = SellerProfile.objects.select_for_update().get(
                pk=self.get_object().pk
            )
            if profile.kyc_status != SellerProfile.KycStatus.PENDING:
                raise ValidationError(
                    {"kyc_status": "Only pending KYC can be reviewed."}
                )
            profile.kyc_status = status_value
            profile.rejection_reason = reason
            profile.reviewed_at = timezone.now()
            profile.reviewed_by = request.user
            profile.save(
                update_fields=(
                    "kyc_status",
                    "rejection_reason",
                    "reviewed_at",
                    "reviewed_by",
                    "updated_at",
                )
            )
        return Response(
            {"status": "success", "data": self.get_serializer(profile).data}
        )
