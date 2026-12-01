from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)

from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .admin_scopes import ADMIN_SCOPE_PATHS
from .models import User
from .permissions import IsAdmin, IsUnrestrictedAdmin
from .roles import ADMIN_ROLE


class DelegatedAdminSerializer(serializers.ModelSerializer):
    admin_scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=tuple(ADMIN_SCOPE_PATHS)),
        max_length=len(ADMIN_SCOPE_PATHS),
    )
    password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128
    )

    class Meta:
        model = User
        fields = ("id", "email", "password", "admin_scopes")

    def validate_admin_scopes(self, value):
        return list(dict.fromkeys(value))

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        try:
            validate_password(password, user)
        except DjangoValidationError as error:
            raise serializers.ValidationError({"password": error.messages}) from error
        try:
            with transaction.atomic():
                user = User.objects.create_user(password=password, **validated_data)
                user.groups.add(Group.objects.get(name=ADMIN_ROLE))
        except IntegrityError as error:
            if User.objects.filter(email__iexact=user.email).exists():
                raise serializers.ValidationError(
                    {"email": "This email is already in use."}
                ) from error
            raise
        return user


class DelegatedAdminView(GenericAPIView):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = DelegatedAdminSerializer
    pagination_class = CataloguePageNumberPagination

    def get_queryset(self):
        return User.objects.filter(
            admin_scopes__isnull=False, is_superuser=False, groups__name=ADMIN_ROLE
        ).order_by("email")

    def get(self, request, pk=None):
        if pk is not None:
            user = get_object_or_404(self.get_queryset(), pk=pk)
            return Response(
                {"status": "success", "data": self.get_serializer(user).data}
            )
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def post(self, request, pk=None):
        if pk is not None:
            return self.http_method_not_allowed(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {"status": "success", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def patch(self, request, pk=None):
        if pk is None:
            return self.http_method_not_allowed(request)
        with transaction.atomic():
            user = get_object_or_404(self.get_queryset().select_for_update(), pk=pk)
            serializer = self.get_serializer(
                user,
                data={"admin_scopes": request.data.get("admin_scopes")},
                partial=True,
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response({"status": "success", "data": serializer.data})


class AdminPasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(
        trim_whitespace=False, max_length=128, write_only=True
    )
    new_password = serializers.CharField(
        trim_whitespace=False, max_length=128, write_only=True
    )


class AdminPasswordView(GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = AdminPasswordSerializer
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_password"

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        current = serializer.validated_data["current_password"]
        new = serializer.validated_data["new_password"]
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if not user.check_password(current):
                raise serializers.ValidationError(
                    {"current_password": "Current password is incorrect."}
                )
            if current == new:
                raise serializers.ValidationError(
                    {"new_password": "Choose a different password."}
                )
            try:
                validate_password(new, user)
            except DjangoValidationError as error:
                raise serializers.ValidationError(
                    {"new_password": error.messages}
                ) from error
            user.set_password(new)
            user.save(update_fields=("password",))
            BlacklistedToken.objects.bulk_create(
                [
                    BlacklistedToken(token_id=pk)
                    for pk in OutstandingToken.objects.filter(user=user).values_list(
                        "pk", flat=True
                    )
                ],
                ignore_conflicts=True,
            )
        return Response(
            {
                "status": "success",
                "data": {"message": "Password changed. Sign in again."},
            }
        )
