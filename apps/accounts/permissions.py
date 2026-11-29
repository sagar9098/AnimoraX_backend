from rest_framework.permissions import BasePermission

from .roles import (
    ADMIN_ROLE,
    CUSTOMER_ROLE,
    DELIVERY_PARTNER_ROLE,
    SELLER_ROLE,
    SUPPORT_AGENT_ROLE,
)


class HasAnyRole(BasePermission):
    allowed_roles = frozenset()

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        return user.groups.filter(name__in=self.allowed_roles).exists()


class IsCustomer(HasAnyRole):
    allowed_roles = frozenset({CUSTOMER_ROLE})


class IsAdmin(HasAnyRole):
    allowed_roles = frozenset({ADMIN_ROLE})


class IsUnrestrictedAdmin(IsAdmin):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (
            request.user.is_superuser or request.user.admin_scopes is None
        )


class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_superuser)


class IsSeller(HasAnyRole):
    allowed_roles = frozenset({SELLER_ROLE})


class IsSellerOrAdmin(HasAnyRole):
    allowed_roles = frozenset({SELLER_ROLE, ADMIN_ROLE})


class IsSupportAgentOrAdmin(HasAnyRole):
    allowed_roles = frozenset({SUPPORT_AGENT_ROLE, ADMIN_ROLE})


class IsDeliveryPartnerOrAdmin(HasAnyRole):
    allowed_roles = frozenset({DELIVERY_PARTNER_ROLE, ADMIN_ROLE})
