from django.contrib import admin

from .models import HomepageSection, RecentlyViewed, Wishlist, WishlistItem


@admin.register(HomepageSection)
class HomepageSectionAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "section_type",
        "audience",
        "platform",
        "sort_order",
        "is_active",
    )
    list_filter = ("section_type", "audience", "platform", "is_active")
    search_fields = ("title", "subtitle")
    ordering = ("sort_order",)


class ReadOnlyCustomerStateAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Wishlist, ReadOnlyCustomerStateAdmin)
admin.site.register(WishlistItem, ReadOnlyCustomerStateAdmin)
admin.site.register(RecentlyViewed, ReadOnlyCustomerStateAdmin)
