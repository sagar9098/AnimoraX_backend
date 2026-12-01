from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAdmin, IsDeliveryPartnerOrAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.media import claim_media_assets

from .api import AdminResource, EnvelopeMixin
from .models import (
    DeliveryLocation,
    DeliveryProfile,
    EmergencyContact,
)


class DeliveryProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryProfile
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        staff = attrs.get("staff", getattr(self.instance, "staff", None))
        if (
            not staff
            or not staff.is_active
            or not staff.groups.filter(name="delivery_partner").exists()
        ):
            raise ValidationError(
                {"staff": "Choose an active delivery representative."}
            )
        owner = attrs.get("seller", getattr(self.instance, "seller", None))
        request = self.context["request"]
        if not IsAdmin().has_permission(request, self.context["view"]):
            if owner and owner.pk != request.user.pk:
                raise PermissionDenied("Use your own store.")
            attrs["seller"] = request.user
        asset = attrs.get("identity_asset")
        if asset and (
            asset.owner_id != request.user.pk
            or asset.purpose != "seller_kyc"
            or asset.status != "clean"
        ):
            raise ValidationError(
                {
                    "identity_asset": (
                        "Use a scanned identity document uploaded by this account."
                    )
                }
            )
        return attrs


class DeliveryProfileViewSet(AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = DeliveryProfileSerializer
    search_fields = ("staff__email", "staff__first_name")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DeliveryProfile.objects.none()
        qs = DeliveryProfile.objects.select_related("staff")
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(seller=self.request.user)
        )

    def save_profile(self, serializer):
        with transaction.atomic():
            asset = serializer.validated_data.get("identity_asset")
            staff = serializer.validated_data.get(
                "staff", getattr(serializer.instance, "staff", None)
            )
            if asset and (
                not serializer.instance
                or asset.pk != serializer.instance.identity_asset_id
            ):
                claim_media_assets(
                    owner=self.request.user,
                    asset_ids=[asset.pk],
                    purpose="seller_kyc",
                    claim_type="delivery_identity",
                    claim_id=staff.pk,
                )
            serializer.save()

    def perform_create(self, serializer):
        self.save_profile(serializer)

    def perform_update(self, serializer):
        self.save_profile(serializer)


class DeliveryLocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryLocation
        exclude = ("staff",)
        read_only_fields = ("created_at", "updated_at")

    def validate_assignment(self, assignment):
        if (
            assignment.staff_id != self.context["request"].user.pk
            or assignment.completed_at
        ):
            raise PermissionDenied("Use your current assigned delivery.")
        return assignment


class DeliveryLocationViewSet(AdminResource):
    permission_classes = (IsDeliveryPartnerOrAdmin,)
    serializer_class = DeliveryLocationSerializer
    http_method_names = ("get", "post", "head", "options")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DeliveryLocation.objects.none()
        qs = DeliveryLocation.objects.all()
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(staff=self.request.user)
        )

    def perform_create(self, serializer):
        serializer.save(staff=self.request.user)


class EmergencyContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmergencyContact
        exclude = ("user",)
        read_only_fields = ("created_at", "updated_at")


class EmergencyContactViewSet(AdminResource):
    permission_classes = (IsDeliveryPartnerOrAdmin,)
    serializer_class = EmergencyContactSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EmergencyContact.objects.none()
        return EmergencyContact.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class OwnDeliveryProfileView(EnvelopeMixin, APIView):
    permission_classes = (IsDeliveryPartnerOrAdmin,)

    def get(self, request):
        row = get_object_or_404(DeliveryProfile, staff=request.user)
        return Response({"is_online": row.is_online, "is_active": row.is_active})

    def patch(self, request):
        class AvailabilitySerializer(serializers.Serializer):
            is_online = serializers.BooleanField()

        form = AvailabilitySerializer(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            row = get_object_or_404(
                DeliveryProfile.objects.select_for_update(), staff=request.user
            )
            if not row.is_active:
                raise ValidationError("This delivery profile is inactive.")
            row.is_online = form.validated_data["is_online"]
            row.save(update_fields=("is_online", "updated_at"))
        return Response({"is_online": row.is_online, "is_active": row.is_active})
