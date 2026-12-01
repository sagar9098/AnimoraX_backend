from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError
from rest_framework.viewsets import ModelViewSet

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.storefront.currency import get_store_currency

from .api import EnvelopeMixin
from .models import CommerceExpense


class ExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommerceExpense
        fields = "__all__"
        read_only_fields = ("owner", "currency", "created_at", "updated_at")
        validators = []

    def validate_reference(self, value):
        qs = CommerceExpense.objects.filter(
            owner=self.context["request"].user, reference=value
        )
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError("This expense reference is already recorded.")
        return value


class ExpenseViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ExpenseSerializer
    http_method_names = ("get", "post", "head", "options")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return CommerceExpense.objects.none()
        qs = CommerceExpense.objects.order_by("-incurred_on", "-created_at")
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(owner=self.request.user)
        )

    def perform_create(self, serializer):
        from apps.accounts.models import User

        try:
            with transaction.atomic():
                User.objects.select_for_update().get(pk=self.request.user.pk)
                serializer.save(owner=self.request.user, currency=get_store_currency())
        except IntegrityError as error:
            raise ValidationError(
                "This expense reference is already recorded."
            ) from error
