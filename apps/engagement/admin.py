from django.contrib import admin

from .models import (
    Notification,
    NotificationAttempt,
    NotificationTemplate,
    NotificationPreference,
    ProductReview,
    ReviewMedia,
    SellerReview,
    SupportMessage,
    SupportTicket,
    SupportTicketHistory,
)


@admin.register(ProductReview)
class ProductReviewAdmin(admin.ModelAdmin):
    list_display = ("product", "customer", "rating", "status", "created_at")
    list_filter = ("status", "rating")
    readonly_fields = ("moderated_at", "created_at", "updated_at")


@admin.register(SellerReview)
class SellerReviewAdmin(admin.ModelAdmin):
    list_display = ("seller", "customer", "rating", "status", "created_at")
    list_filter = ("status", "rating")


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ("code", "channel", "preference_category", "is_active", "updated_at")
    list_filter = ("channel", "preference_category", "is_active")


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ("subject", "customer", "status", "priority", "assigned_to")
    list_filter = ("status", "priority")


for model in (
    NotificationPreference,
    ReviewMedia,
    Notification,
    NotificationAttempt,
    SupportMessage,
    SupportTicketHistory,
):
    admin.site.register(model)
