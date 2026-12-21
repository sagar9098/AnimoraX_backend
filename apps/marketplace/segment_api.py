from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers

from .api import AdminResource
from .customer_segments import segment_users, validate_segment_filters
from .models import CustomerSegment


class SegmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerSegment
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate_filters(self, value):
        return validate_segment_filters(value)


class SegmentViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = SegmentSerializer
    queryset = CustomerSegment.objects.all()
    search_fields = ("name",)

    @action(detail=False, methods=["get"])
    def customers(self, request, **kwargs):
        from django.db.models import Q

        from apps.accounts.models import User

        users = User.objects.filter(
            is_active=True, deleted_at__isnull=True, groups__name="customer"
        ).distinct()
        term = request.query_params.get("q", "").strip()[:100]
        if term:
            users = users.filter(
                Q(email__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
            )
        return Response(
            {
                "results": list(
                    users.order_by("email").values(
                        "id", "email", "first_name", "last_name"
                    )[:30]
                )
            }
        )

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None, **kwargs):
        users = segment_users(self.get_object().filters)
        return Response(
            {
                "count": users.count(),
                "sample": list(users.order_by("pk").values("id", "email")[:20]),
            }
        )
