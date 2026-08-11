from apps.accounts.permissions import IsCustomer


class IsGuestOrCustomer(IsCustomer):
    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return True
        return super().has_permission(request, view)
