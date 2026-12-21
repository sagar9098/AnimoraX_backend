from django.urls import path, re_path
from rest_framework.routers import DefaultRouter

from . import api
from .ai import BlogAIView, SellerAIView, SellerImageAnalysisView, ShoppingAIView
from .ai_history import AIConversationViewSet, AIUsageAdminViewSet
from .ai_images import AIImageJobViewSet
from .ai_sections import ProductSectionView
from .bulk import CatalogueExportView, CatalogueImportView
from .catalogue_admin import AdminImageViewSet, AdminProductViewSet, AdminVariantViewSet
from .commerce_policies import (
    BonusCampaignViewSet,
    CurrencyAdminViewSet,
    CurrencyListViewSet,
    CurrencyQuoteView,
)
from .currency_conversion import ConversionAdminView
from .customer_activity import PersonalRecommendationsView, SearchActivityViewSet
from .customer_communications import (
    NewsletterDeliveryAdminViewSet,
    NewsletterTokenView,
    NewsletterView,
    ReviewRepliesViewSet,
    StoreReviewViewSet,
    SubscribersAdminViewSet,
)
from .delivery import (
    CashRemittanceViewSet,
    DeliveryBalanceView,
    DeliveryManagementViewSet,
    DeliveryWithdrawalViewSet,
    StaffDeliveryViewSet,
)
from .delivery_profiles import (
    DeliveryLocationViewSet,
    DeliveryProfileViewSet,
    EmergencyContactViewSet,
    OwnDeliveryProfileView,
)
from .digital import CustomerDownloadViewSet, DigitalAssetViewSet
from .digital_catalogue import (
    CreatorViewSet,
    DigitalMetadataViewSet,
    DigitalOrderFileViewSet,
    PublisherViewSet,
)
from .editorial import (
    BlogCategoryViewSet,
    ContentTranslationViewSet,
    EditorialViewSet,
    ProductTranslationViewSet,
)
from .erp import (
    ERPAdminViewSet,
    ERPDeliveryAdminViewSet,
    ERPProductViewSet,
    ERPReadViewSet,
)
from .expenses import ExpenseViewSet
from .guest_checkout import GuestCheckoutView
from .guest_digital import GuestDigitalView
from .integrations import IntegrationStatusView, IntegrationView
from .offers import PublicOffersView, SellerClearanceViewSet
from .order_collections import ManualCollectionRefundView, OrderCollectionView
from .order_reductions import AdminReductionViewSet, CustomerReductionViewSet
from .order_revisions import OrderRevisionView
from .paid_revisions import PaidRevisionAdminViewSet, PaidRevisionCustomerViewSet
from .payment_fields import PayoutProfileViewSet
from .pos_holds import PosHeldCartViewSet
from .product_previews import ProductPreviewImageView, ProductPreviewsView
from .push import PushConfigView, PushDeviceView
from .reports import CommerceReportView
from .segment_api import SegmentViewSet
from .seller_campaigns import SellerCampaignReviewViewSet, SellerCampaignViewSet
from .seo import PageSEOAdminViewSet, PublicSEOView
from .shipping_controls import CategoryShippingViewSet, DeliveryEstimateView
from .site_operations import (
    AnalyticsAdminViewSet,
    AnalyticsPublicViewSet,
    ErrorRouteAdminViewSet,
    ErrorRouteResolveView,
    ErrorVisitView,
)
from .sms_setup import SmsSetupView
from .social import GoogleCallbackView, GoogleStartView
from .social_providers import SocialCallbackView, SocialStartView
from .staff_order_edits import (
    AdminStaffChangeViewSet,
    RecoveryAdminView,
    StaffChangeViewSet,
    StaffOrderEditView,
)
from .tax_policies import NamedTaxViewSet, ProductTaxView
from .whatsapp_setup import WhatsAppSetupView

router = DefaultRouter()
router.register(
    "seller/marketplace/notification-campaigns",
    SellerCampaignViewSet,
    basename="seller-notification-campaigns",
)
router.register(
    "admin/marketplace/seller-notification-campaigns",
    SellerCampaignReviewViewSet,
    basename="seller-notification-campaign-review",
)

router.register(
    "admin/marketplace/segments", SegmentViewSet, basename="customer-segments"
)
router.register(
    "admin/marketplace/pos-holds", PosHeldCartViewSet, basename="admin-pos-holds"
)
router.register(
    "seller/marketplace/pos-holds", PosHeldCartViewSet, basename="seller-pos-holds"
)
router.register(
    "seller/marketplace/order-edits", StaffChangeViewSet, basename="staff-order-edits"
)
router.register(
    "admin/orders/edits", AdminStaffChangeViewSet, basename="admin-staff-order-edits"
)
router.register(
    "marketplace/order-reductions",
    CustomerReductionViewSet,
    basename="order-reductions",
)
router.register(
    "admin/marketplace/order-reductions",
    AdminReductionViewSet,
    basename="admin-order-reductions",
)

router.register(
    "admin/marketplace/newsletter-deliveries",
    NewsletterDeliveryAdminViewSet,
    basename="admin-newsletter-deliveries",
)

router.register(
    "admin/marketplace/digital-creators",
    CreatorViewSet,
    basename="admin-digital-creators",
)
router.register(
    "admin/marketplace/publishing-houses",
    PublisherViewSet,
    basename="admin-publishing-houses",
)
router.register(
    "admin/marketplace/digital-metadata",
    DigitalMetadataViewSet,
    basename="admin-digital-metadata",
)
router.register(
    "admin/marketplace/digital-order-files",
    DigitalOrderFileViewSet,
    basename="admin-digital-order-files",
)

router.register(
    "marketplace/paid-revisions", PaidRevisionCustomerViewSet, basename="paid-revisions"
)
router.register(
    "admin/marketplace/paid-revisions",
    PaidRevisionAdminViewSet,
    basename="admin-paid-revisions",
)
router.register("seller/marketplace/ai-images", AIImageJobViewSet, basename="ai-images")
router.register(
    "admin/marketplace/delivery-profiles",
    DeliveryProfileViewSet,
    basename="admin-delivery-profiles",
)
router.register(
    "seller/marketplace/delivery-profiles",
    DeliveryProfileViewSet,
    basename="seller-delivery-profiles",
)
router.register(
    "delivery/locations", DeliveryLocationViewSet, basename="delivery-locations"
)
router.register(
    "delivery/emergency-contacts",
    EmergencyContactViewSet,
    basename="delivery-emergency-contacts",
)
router.register(
    "seller/marketplace/digital-creators", CreatorViewSet, basename="digital-creators"
)
router.register(
    "seller/marketplace/publishing-houses",
    PublisherViewSet,
    basename="publishing-houses",
)
router.register(
    "seller/marketplace/digital-metadata",
    DigitalMetadataViewSet,
    basename="digital-metadata",
)
router.register(
    "seller/marketplace/digital-order-files",
    DigitalOrderFileViewSet,
    basename="digital-order-files",
)
router.register(
    "admin/marketplace/named-taxes", NamedTaxViewSet, basename="named-taxes"
)
router.register(
    "admin/marketplace/erp-connections", ERPAdminViewSet, basename="erp-connections"
)
router.register(
    "admin/marketplace/erp-deliveries",
    ERPDeliveryAdminViewSet,
    basename="erp-deliveries",
)
router.register("erp/orders", ERPReadViewSet, basename="erp-orders")
router.register("erp/products", ERPProductViewSet, basename="erp-products")
router.register(
    "marketplace/ai/conversations", AIConversationViewSet, basename="ai-conversations"
)
router.register("admin/marketplace/ai-usage", AIUsageAdminViewSet, basename="ai-usage")
router.register("admin/marketplace/editorial", EditorialViewSet, basename="editorial")
router.register(
    "admin/marketplace/product-translations",
    ProductTranslationViewSet,
    basename="admin-product-translations",
)
router.register(
    "seller/marketplace/product-translations",
    ProductTranslationViewSet,
    basename="seller-product-translations",
)
router.register(
    "admin/marketplace/content-translations",
    ContentTranslationViewSet,
    basename="content-translations",
)
router.register(
    "admin/marketplace/blog-categories", BlogCategoryViewSet, basename="blog-categories"
)
router.register(
    "marketplace/search-history", SearchActivityViewSet, basename="search-history"
)
router.register(
    "admin/marketplace/analytics", AnalyticsAdminViewSet, basename="analytics-admin"
)
router.register(
    "marketplace/analytics", AnalyticsPublicViewSet, basename="analytics-public"
)
router.register(
    "admin/marketplace/error-routes", ErrorRouteAdminViewSet, basename="error-routes"
)
router.register(
    "seller/marketplace/category-shipping",
    CategoryShippingViewSet,
    basename="seller-category-shipping",
)
router.register(
    "admin/marketplace/category-shipping",
    CategoryShippingViewSet,
    basename="admin-category-shipping",
)
router.register(
    "seller/marketplace/payout-profiles",
    PayoutProfileViewSet,
    basename="payout-profiles",
)
router.register(
    "admin/marketplace/currencies", CurrencyAdminViewSet, basename="currency-admin"
)
router.register(
    "marketplace/currencies", CurrencyListViewSet, basename="display-currencies"
)
router.register(
    "admin/marketplace/funding-bonuses",
    BonusCampaignViewSet,
    basename="funding-bonuses",
)
router.register(
    "admin/marketplace/subscribers",
    SubscribersAdminViewSet,
    basename="newsletter-subscribers",
)
router.register(
    "admin/marketplace/reviews", StoreReviewViewSet, basename="admin-store-reviews"
)
router.register(
    "seller/marketplace/reviews", StoreReviewViewSet, basename="seller-store-reviews"
)
router.register(
    r"marketplace/reviews/(?P<review_id>[^/.]+)/replies",
    ReviewRepliesViewSet,
    basename="review-replies",
)
router.register(
    "seller/marketplace/clearance", SellerClearanceViewSet, basename="seller-clearance"
)
router.register("admin/marketplace/seo", PageSEOAdminViewSet, basename="page-seo")
router.register(
    "admin/marketplace/expenses", ExpenseViewSet, basename="admin-commerce-expense"
)
router.register(
    "seller/marketplace/expenses", ExpenseViewSet, basename="seller-commerce-expense"
)
router.register(
    "admin/marketplace/delivery-assignments",
    DeliveryManagementViewSet,
    basename="admin-delivery-assignment",
)
router.register(
    "seller/marketplace/delivery-assignments",
    DeliveryManagementViewSet,
    basename="seller-delivery-assignment",
)
router.register(
    "delivery/assignments", StaffDeliveryViewSet, basename="staff-delivery-assignment"
)
router.register(
    "admin/marketplace/delivery-remittances",
    CashRemittanceViewSet,
    basename="delivery-remittance",
)
router.register(
    "admin/marketplace/delivery-withdrawals",
    DeliveryWithdrawalViewSet,
    basename="admin-delivery-withdrawal",
)
router.register(
    "delivery/withdrawals",
    DeliveryWithdrawalViewSet,
    basename="staff-delivery-withdrawal",
)
router.register(
    "admin/marketplace/products", AdminProductViewSet, basename="product-management"
)
router.register(
    "admin/marketplace/variants", AdminVariantViewSet, basename="variant-management"
)
router.register(
    "admin/marketplace/images", AdminImageViewSet, basename="image-management"
)
router.register(
    "admin/marketplace/broadcasts", api.BroadcastViewSet, basename="broadcasts"
)
router.register(
    "marketplace/offline-payments",
    api.OfflineSubmissionViewSet,
    basename="offline-payments",
)
router.register(
    "admin/marketplace/offline-payments",
    api.OfflineAdminViewSet,
    basename="offline-review",
)
router.register("marketplace/content", api.ContentViewSet, basename="public-content")
router.register("marketplace/stores", api.StoreViewSet, basename="public-stores")
router.register("marketplace/lists", api.CustomerListsView, basename="customer-lists")
router.register(
    "marketplace/messages", api.ConversationViewSet, basename="conversations"
)
router.register("marketplace/topups", api.TopUpViewSet, basename="topups")
router.register("marketplace/downloads", CustomerDownloadViewSet, basename="downloads")
router.register(
    "admin/marketplace/content", api.ContentAdminViewSet, basename="content-admin"
)
router.register(
    "admin/marketplace/wallets", api.AdminWalletViewSet, basename="wallet-admin"
)
router.register(
    "admin/marketplace/coupons", api.CouponAdminViewSet, basename="coupons-admin"
)
router.register(
    "admin/marketplace/promotions",
    api.PromotionAdminViewSet,
    basename="promotions-admin",
)
router.register(
    "admin/marketplace/wholesale", api.WholesaleAdminViewSet, basename="wholesale-admin"
)
router.register(
    "admin/marketplace/withdrawal-methods",
    api.WithdrawalMethodViewSet,
    basename="withdrawal-methods",
)
router.register(
    "admin/marketplace/withdrawals",
    api.AdminWithdrawalViewSet,
    basename="withdrawals-admin",
)
router.register(
    "admin/marketplace/offline-methods",
    api.OfflineMethodViewSet,
    basename="offline-methods",
)
router.register("admin/marketplace/pos", api.PosViewSet, basename="pos-admin")
router.register(
    "seller/marketplace/coupons", api.SellerCouponViewSet, basename="seller-coupons"
)
router.register(
    "seller/marketplace/wholesale",
    api.SellerWholesaleViewSet,
    basename="seller-wholesale",
)
router.register(
    "seller/marketplace/digital", DigitalAssetViewSet, basename="seller-digital"
)
router.register(
    "seller/marketplace/withdrawals",
    api.SellerWithdrawalViewSet,
    basename="seller-withdrawals",
)
router.register("seller/marketplace/pos", api.PosViewSet, basename="seller-pos")

urlpatterns = [
    path("admin/marketplace/sms-setup/", SmsSetupView.as_view()),
    path("admin/marketplace/whatsapp-setup/", WhatsAppSetupView.as_view()),
    path("admin/marketplace/currency-conversion/", ConversionAdminView.as_view()),
    path("admin/orders/edit-collection-refunds/", ManualCollectionRefundView.as_view()),
    path(
        "marketplace/order-reductions/<uuid:pk>/collection/",
        OrderCollectionView.as_view(),
    ),
    path("delivery/profile/", OwnDeliveryProfileView.as_view()),
    path(
        "marketplace/guest/digital/<uuid:item_id>/request-code/",
        GuestDigitalView.as_view(),
    ),
    path(
        "marketplace/guest/digital/<uuid:item_id>/verify/",
        GuestDigitalView.as_view(operation="verify"),
    ),
    path(
        "marketplace/guest/digital/<uuid:item_id>/download/",
        GuestDigitalView.as_view(operation="download"),
    ),
    path(
        "admin/marketplace/products/<uuid:product_id>/taxes/", ProductTaxView.as_view()
    ),
    path(
        "seller/marketplace/products/<uuid:product_id>/taxes/", ProductTaxView.as_view()
    ),
    path(
        "admin/orders/seller-orders/<uuid:part_id>/edit/",
        StaffOrderEditView.as_view(admin_only=True),
    ),
    path("seller/orders/<uuid:part_id>/edit/", StaffOrderEditView.as_view()),
    path("admin/orders/recover-pending/", RecoveryAdminView.as_view()),
    path("marketplace/orders/<uuid:order_id>/revisions/", OrderRevisionView.as_view()),
    path(
        "marketplace/personal-recommendations/", PersonalRecommendationsView.as_view()
    ),
    path("marketplace/resolve-path/", ErrorRouteResolveView.as_view()),
    path("marketplace/error-visits/", ErrorVisitView.as_view()),
    path(
        "seller/marketplace/shipments/<uuid:shipment_id>/estimate/",
        DeliveryEstimateView.as_view(),
    ),
    path(
        "admin/marketplace/shipments/<uuid:shipment_id>/estimate/",
        DeliveryEstimateView.as_view(),
    ),
    path("marketplace/guest/access/", GuestCheckoutView.as_view(operation="access")),
    path("marketplace/guest/quotes/", GuestCheckoutView.as_view()),
    path("marketplace/guest/orders/", GuestCheckoutView.as_view(operation="order")),
    path(
        "marketplace/guest/orders/<uuid:order_id>/",
        GuestCheckoutView.as_view(operation="detail"),
    ),
    path(
        "marketplace/guest/orders/<uuid:order_id>/cancel/",
        GuestCheckoutView.as_view(operation="cancel"),
    ),
    path("marketplace/guest/payments/", GuestCheckoutView.as_view(operation="payment")),
    path(
        "marketplace/guest/orders/<uuid:order_id>/verify-payment/",
        GuestCheckoutView.as_view(operation="verify"),
    ),
    path(
        "marketplace/guest/orders/<uuid:order_id>/payment/",
        GuestCheckoutView.as_view(operation="payment-detail"),
    ),
    path(
        "marketplace/guest/orders/<uuid:order_id>/retry-payment/",
        GuestCheckoutView.as_view(operation="retry"),
    ),
    path("marketplace/currency-quote/", CurrencyQuoteView.as_view()),
    path("marketplace/newsletter/", NewsletterView.as_view()),
    path("marketplace/newsletter/confirm/", NewsletterTokenView.as_view()),
    path(
        "marketplace/newsletter/unsubscribe/",
        NewsletterTokenView.as_view(purpose="unsubscribe"),
    ),
    path("marketplace/offers/", PublicOffersView.as_view()),
    path("marketplace/seo/", PublicSEOView.as_view()),
    re_path(
        r"^marketplace/social/(?P<provider>facebook|apple)/start/$",
        SocialStartView.as_view(),
    ),
    re_path(
        r"^marketplace/social/(?P<provider>facebook|apple)/callback/$",
        SocialCallbackView.as_view(),
    ),
    path("delivery/balance/", DeliveryBalanceView.as_view(), name="delivery-balance"),
    path("marketplace/push/config/", PushConfigView.as_view()),
    path("marketplace/push/device/", PushDeviceView.as_view()),
    path("admin/marketplace/catalogue/import/", CatalogueImportView.as_view()),
    path("admin/marketplace/catalogue/export/", CatalogueExportView.as_view()),
    path("seller/marketplace/catalogue/import/", CatalogueImportView.as_view()),
    path("seller/marketplace/catalogue/export/", CatalogueExportView.as_view()),
    path(
        "admin/marketplace/reports/",
        CommerceReportView.as_view(),
        name="admin-commerce-reports",
    ),
    path(
        "seller/marketplace/reports/",
        CommerceReportView.as_view(),
        name="seller-commerce-reports",
    ),
    path(
        "admin/marketplace/integrations/",
        IntegrationView.as_view(),
        name="commerce-integrations",
    ),
    path(
        "marketplace/integration-status/",
        IntegrationStatusView.as_view(),
        name="commerce-integration-status",
    ),
    path("marketplace/ai/shopping/", ShoppingAIView.as_view(), name="shopping-ai"),
    path("seller/marketplace/ai/", SellerAIView.as_view(), name="seller-ai"),
    path(
        "seller/marketplace/ai/image-analysis/",
        SellerImageAnalysisView.as_view(),
        name="seller-image-analysis",
    ),
    path("admin/marketplace/ai/blog/", BlogAIView.as_view(), name="blog-ai"),
    path(
        "seller/marketplace/products/<uuid:product_id>/ai-sections/",
        ProductSectionView.as_view(),
    ),
    path(
        "seller/marketplace/products/<uuid:product_id>/ai-sections/apply/",
        ProductSectionView.as_view(operation="apply"),
    ),
    path(
        "admin/marketplace/products/<uuid:product_id>/ai-sections/",
        ProductSectionView.as_view(),
    ),
    path(
        "admin/marketplace/products/<uuid:product_id>/ai-sections/apply/",
        ProductSectionView.as_view(operation="apply"),
    ),
    path(
        "marketplace/social/google/start/",
        GoogleStartView.as_view(),
        name="google-start",
    ),
    path(
        "marketplace/social/google/callback/",
        GoogleCallbackView.as_view(),
        name="google-callback",
    ),
    path("marketplace/choices/", api.ChoicesView.as_view(), name="marketplace-choices"),
    path(
        "marketplace/product-previews/",
        ProductPreviewsView.as_view(),
        name="product-previews",
    ),
    path(
        "marketplace/product-previews/<uuid:product_id>/images/<uuid:image_id>/",
        ProductPreviewImageView.as_view(),
        name="product-preview-image",
    ),
    path(
        "admin/marketplace/business/",
        api.BusinessView.as_view(),
        name="business-settings",
    ),
    path(
        "marketplace/config/", api.PublicBusinessView.as_view(), name="public-business"
    ),
    path("marketplace/wallet/", api.WalletView.as_view(), name="customer-wallet"),
    path(
        "marketplace/wallet/redeem/",
        api.WalletRedeemView.as_view(),
        name="redeem-points",
    ),
    path(
        "marketplace/offline-methods/",
        api.OfflinePublicView.as_view(),
        name="public-offline-methods",
    ),
    path(
        "marketplace/apply-seller/", api.SellerApplyView.as_view(), name="apply-seller"
    ),
    path(
        "seller/marketplace/settings/",
        api.StoreSettingsView.as_view(),
        name="seller-settings",
    ),
    *router.urls,
]
