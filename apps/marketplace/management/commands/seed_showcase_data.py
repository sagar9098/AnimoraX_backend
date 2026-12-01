"""Repeatable, local-only showcase fixtures. No external providers are called."""

import hashlib
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.common.models import MediaAsset
from apps.engagement.models import (
    Notification,
    NotificationTemplate,
    SupportMessage,
    SupportTicket,
    SupportTicketHistory,
)
from apps.finance.models import CommissionRule
from apps.finance.services import record_sale
from apps.inventory.models import Inventory, Warehouse
from apps.marketplace import models as m
from apps.marketplace.pos import create_pos_sale
from apps.marketplace.wallets import wallet_change
from apps.marketplace.withdrawals import request_withdrawal, review_withdrawal
from apps.orders.models import Order, SellerOrder
from apps.payments.models import Payment, PaymentProvider, PaymentTransaction
from apps.products.models import (
    Product,
    ProductImage,
    ProductVariant,
    SearchQueryEvent,
    SearchSynonym,
)
from apps.promotions.models import Promotion
from apps.shipping.models import (
    Shipment,
    ShippingMethod,
    ShippingProvider,
    ShippingRate,
    ShippingZone,
)
from apps.storefront.currency import get_store_currency
from apps.storefront.models import RecentlyViewed


class Command(BaseCommand):
    help = "Populate connected customer, seller and admin showcase data (DEBUG only)."

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Showcase data is restricted to DEBUG environments.")
        customers = list(
            User.objects.filter(
                email__endswith="@demo.animorax.local",
                seller_profile__isnull=True,
                is_staff=False,
            )
            .exclude(groups__name="delivery_partner")
            .order_by("email")
        )
        products = list(
            Product.objects.filter(seller__email__endswith="@demo.animorax.local")
            .exclude(slug__startswith="showcase-")
            .order_by("slug")
        )
        if not customers or not products:
            raise CommandError("Run seed_demo_data first.")
        sellers = list(
            User.objects.filter(pk__in={p.seller_id for p in products}).order_by(
                "email"
            )
        )
        admin = User.objects.filter(is_superuser=True, is_active=True).first()
        if not admin:
            raise CommandError("An active administrator is required.")
        now = timezone.now()
        currency = get_store_currency()
        business, _ = m.BusinessSettings.objects.get_or_create(pk=1)
        for feature in (
            "wallet_enabled",
            "loyalty_enabled",
            "pos_enabled",
            "digital_products_enabled",
            "wholesale_enabled",
            "referral_enabled",
            "offline_payment_enabled",
            "clearance_enabled",
            "delivery_staff_enabled",
        ):
            setattr(business, feature, True)
        business.save()
        self.content(now, products)
        for i, customer in enumerate(customers):
            for kind, amount, points, reason in (
                (
                    "credit",
                    Decimal(1000 + i * 125),
                    500 + i * 25,
                    "Welcome shopping credit",
                ),
                ("adjustment", Decimal("-150"), 0, "Demo purchase credit adjustment"),
                ("reward", Decimal("75"), 100, "Loyalty milestone reward"),
            ):
                wallet_change(
                    user=customer,
                    currency=currency,
                    amount=amount,
                    points=points,
                    kind=kind,
                    reference=f"showcase:{customer.pk}:{kind}",
                    reason=f"{reason} (demo)",
                    actor=admin,
                )
            if i:
                m.Referral.objects.get_or_create(
                    customer=customer, defaults={"referrer": customers[0]}
                )
            for j in range(3):
                product = products[(i + j) % len(products)]
                RecentlyViewed.objects.get_or_create(user=customer, product=product)
                m.CompareItem.objects.get_or_create(customer=customer, product=product)
            seller = sellers[i % len(sellers)]
            m.StoreFollow.objects.get_or_create(customer=customer, seller=seller)
            conversation, _ = m.Conversation.objects.get_or_create(
                customer=customer, seller=seller
            )
            for sender, body in (
                (customer, "Hi! Is this collection suitable for everyday use?"),
                (
                    seller,
                    (
                        "Absolutely. Each item includes care instructions and "
                        "quality checks before dispatch."
                    ),
                ),
                (
                    customer,
                    "Thank you! Could you include the care guide with my order?",
                ),
            ):
                m.Message.objects.get_or_create(
                    conversation=conversation, sender=sender, body=body
                )
            variant = ProductVariant.objects.filter(
                product=products[i % len(products)]
            ).first()
            if variant:
                m.RestockSubscription.objects.get_or_create(
                    customer=customer, variant=variant, defaults={"notified_at": now}
                )
        self.commerce(now, currency, admin, sellers, products)
        self.operations(now, currency, admin, sellers, customers, products)
        self.activity(now, currency, admin, customers)
        self.return_history(admin)
        self.support(now, admin, customers)
        self.stdout.write(
            self.style.SUCCESS(
                "Showcase data populated; existing accounts and "
                "external gateway credentials preserved."
            )
        )

    def content(self, now, products):
        entries = [
            (
                "page",
                "about-us",
                "Thoughtfully chosen. Everyday favourites.",
                (
                    "We bring together independent stores, considered "
                    "design and practical essentials. Explore collections "
                    "selected for quality, comfort and everyday living."
                ),
            ),
            (
                "page",
                "shipping-policy",
                "Shipping and delivery",
                (
                    "Delivery estimates appear at checkout. Track each "
                    "package in your account. International duties and "
                    "import restrictions depend on the destination country."
                ),
            ),
            (
                "page",
                "returns-policy",
                "Returns made simple",
                (
                    "Open an eligible return from your order details. Keep "
                    "the original packaging and select the items you would "
                    "like to return. Your order displays the applicable "
                    "return window."
                ),
            ),
            (
                "page",
                "contact-us",
                "Here to help",
                (
                    "Contact our support team through your account for "
                    "product advice, order updates and returns. Include "
                    "your order number so we can help you quickly."
                ),
            ),
            (
                "page",
                "privacy-policy",
                "Your privacy matters",
                (
                    "This is a demonstration storefront. Use fictional "
                    "contact details when trying the shopping experience. "
                    "Replace this sample policy before publishing a live "
                    "store."
                ),
            ),
            (
                "page",
                "terms-and-conditions",
                "Shopping terms",
                (
                    "These are sample terms for a demonstration "
                    "marketplace. Product prices and availability may "
                    "change. Replace this content with your business terms "
                    "before launch."
                ),
            ),
            (
                "blog",
                "build-a-capsule-wardrobe",
                "A wardrobe that works harder",
                (
                    "Start with comfortable essentials, add versatile "
                    "layers, and choose accessories you will reach for "
                    "every day. A considered wardrobe puts quality and "
                    "personal style first."
                ),
            ),
            (
                "blog",
                "weekend-home-refresh",
                "Small updates, a calmer home",
                (
                    "Warm textures, useful storage and a few carefully "
                    "chosen accents can transform a room. Begin with the "
                    "spaces you use most and keep the details personal."
                ),
            ),
            (
                "blog",
                "everyday-tech-guide",
                "Everyday tech, thoughtfully chosen",
                (
                    "Look for reliable battery life, comfortable "
                    "ergonomics and useful compatibility. Compare "
                    "specifications and choose the features that fit your "
                    "routine."
                ),
            ),
            (
                "blog",
                "gifting-guide",
                "Gifts they will use and love",
                (
                    "Choose a gift around a favourite activity: cooking, "
                    "music, travel or a quiet evening at home. Useful "
                    "details and thoughtful presentation make it memorable."
                ),
            ),
            (
                "faq",
                "track-my-order",
                "How can I track my order?",
                (
                    "Open your account, select Orders and choose the "
                    "shipment. Orders from several sellers may arrive in "
                    "separate packages."
                ),
            ),
            (
                "faq",
                "payment-options",
                "Which payment methods can I use?",
                (
                    "Available payment methods appear at checkout. This "
                    "local demo does not process real online payments."
                ),
            ),
            (
                "faq",
                "request-a-return",
                "How do I request a return?",
                (
                    "Open an eligible delivered order, choose the items "
                    "and provide a reason. The support team will review "
                    "your request."
                ),
            ),
            (
                "faq",
                "seller-enquiries",
                "Can I contact a seller?",
                (
                    "Use the store message feature to ask about sizing, "
                    "materials or availability before placing an order."
                ),
            ),
        ]
        for i, (kind, slug, title, body) in enumerate(entries):
            image = products[i % len(products)].images.first()
            m.ContentPage.objects.get_or_create(
                slug=slug,
                defaults={
                    "kind": kind,
                    "title": title,
                    "body": body,
                    "excerpt": body[:250],
                    "image_url": image.image_url if image and kind == "blog" else "",
                    "published": True,
                    "publish_at": now - timedelta(days=20 - i),
                    "position": i,
                    "seo_title": title,
                    "seo_description": body[:160],
                    "category": "Shopping guides"
                    if kind == "blog"
                    else "Customer care",
                },
            )
        for path, title in (
            ("/", "AnimoraX | Everyday discoveries"),
            ("/shop", "Shop curated collections | AnimoraX"),
            ("/offers", "Latest offers | AnimoraX"),
            ("/stores", "Discover independent stores | AnimoraX"),
            ("/blog", "Ideas and inspiration | AnimoraX"),
        ):
            m.PageSEO.objects.get_or_create(
                path=path,
                defaults={
                    "title": title,
                    "description": (
                        "Discover quality essentials, independent stores and "
                        "thoughtful collections for everyday living."
                    ),
                },
            )

    def commerce(self, now, currency, admin, sellers, products):
        CommissionRule.objects.get_or_create(
            name="Showcase marketplace commission",
            defaults={
                "scope": "global",
                "rate": Decimal("8"),
                "effective_from": now - timedelta(days=365),
                "priority": 200,
            },
        )
        cash, _ = PaymentProvider.objects.get_or_create(
            code="showcase-cash",
            defaults={
                "name": "Demo cash collection (historical)",
                "adapter_code": "internal_cash",
                "key_secret_env_var": "SHOWCASE_UNUSED_SECRET",
                "webhook_secret_env_var": "SHOWCASE_UNUSED_WEBHOOK",
                "is_active": False,
            },
        )
        for order in Order.objects.filter(
            idempotency_key__startswith="demo-order-", status="delivered"
        ):
            payment, _ = Payment.objects.get_or_create(
                order=order,
                defaults={
                    "provider": cash,
                    "idempotency_key": f"showcase-payment:{order.pk}",
                    "status": "captured",
                    "amount": order.grand_total,
                    "currency": order.currency,
                    "provider_payment_id": f"DEMO-CASH-{order.pk}",
                    "paid_at": order.updated_at,
                },
            )
            if payment.provider_id == cash.pk:
                Payment.objects.filter(pk=payment.pk).update(
                    created_at=order.placed_at, updated_at=order.updated_at
                )
                event, _ = PaymentTransaction.objects.get_or_create(
                    idempotency_key=f"showcase-capture:{order.pk}",
                    defaults={
                        "payment": payment,
                        "transaction_type": "verify",
                        "status": "success",
                        "amount": order.grand_total,
                        "currency": order.currency,
                        "provider_reference": payment.provider_payment_id,
                        "snapshot": {
                            "demo": True,
                            "method": "cash",
                            "external_request": False,
                        },
                    },
                )
                PaymentTransaction.objects.filter(pk=event.pk).update(
                    created_at=order.updated_at
                )
            for seller_order in order.seller_orders.filter(status="delivered"):
                record_sale(seller_order=seller_order)
        method, _ = m.WithdrawalMethod.objects.get_or_create(
            name="Demo bank transfer",
            defaults={
                "instructions": (
                    "Fictional demo settlement only; no bank transfer is initiated."
                )
            },
        )
        m.OfflinePaymentMethod.objects.get_or_create(
            name="Demo bank deposit",
            defaults={
                "instructions": (
                    "Sample account DEMO-000123. Do not transfer real funds."
                ),
                "is_active": False,
            },
        )
        provider = ShippingProvider.objects.filter(adapter_code="manual").first()
        for i, seller in enumerate(sellers):
            image = next(
                (
                    p.images.first()
                    for p in products
                    if p.seller_id == seller.pk and p.images.exists()
                ),
                None,
            )
            m.StoreSettings.objects.get_or_create(
                seller=seller,
                defaults={
                    "announcement": (
                        "Fresh arrivals are here. Explore our thoughtfully "
                        "selected favourites."
                    ),
                    "banner_url": image.image_url if image else "",
                    "seo_title": f"{seller.first_name}'s collection",
                    "seo_description": (
                        "Quality essentials, careful packaging and friendly service."
                    ),
                },
            )
            if provider:
                zone, _ = ShippingZone.objects.get_or_create(
                    seller=seller,
                    name="Demo domestic delivery",
                    defaults={"countries": ["IN"], "is_active": False},
                )
                for name, kind, amount, minimum in (
                    ("Standard delivery", "flat", "79", "0"),
                    ("Free delivery over 1499", "free", "0", "1499"),
                ):
                    shipping_method, _ = ShippingMethod.objects.get_or_create(
                        seller=seller,
                        zone=zone,
                        name=name,
                        defaults={
                            "provider": provider,
                            "kind": kind,
                            "currency": currency,
                            "minimum_order": Decimal(minimum),
                            "is_active": False,
                        },
                    )
                    ShippingRate.objects.get_or_create(
                        method=shipping_method,
                        minimum_weight=0,
                        defaults={"amount": Decimal(amount)},
                    )
            for j in range(6):
                m.CommerceExpense.objects.get_or_create(
                    owner=seller,
                    reference=f"SHOWCASE-EXP-{j}",
                    defaults={
                        "category": ("Packaging", "Marketing", "Logistics")[j % 3],
                        "description": (
                            "Recyclable shipping materials",
                            "Seasonal collection photography",
                            "Local fulfilment supplies",
                        )[j % 3]
                        + " (demo)",
                        "amount": Decimal(250 + i * 80 + j * 125),
                        "currency": currency,
                        "incurred_on": (now - timedelta(days=5 + j * 12)).date(),
                    },
                )
            if SellerOrder.objects.filter(seller=seller, status="delivered").exists():
                key = f"showcase-withdrawal:{seller.pk}"
                if not m.WithdrawalRequest.objects.filter(idempotency_key=key).exists():
                    withdrawal = request_withdrawal(
                        seller=seller,
                        amount=max(
                            Decimal("100"),
                            m.BusinessSettings.objects.get(pk=1).minimum_withdrawal,
                        ),
                        method=method,
                        account_details="Fictional account ending 0000; demo only",
                        idempotency_key=key,
                    )
                    if i % 3:
                        withdrawal = review_withdrawal(
                            withdrawal=withdrawal,
                            actor=admin,
                            status="approved",
                            note="Demo settlement review",
                        )
                    if i % 3 == 2:
                        review_withdrawal(
                            withdrawal=withdrawal,
                            actor=admin,
                            status="paid",
                            note="Simulated historical payout; no real transfer",
                            payment_reference=f"DEMO-PAYOUT-{i}",
                        )
        for product in products[:24]:
            for variant in product.variants.all()[:2]:
                for quantity, factor in ((5, "0.95"), (10, "0.90")):
                    m.WholesalePrice.objects.get_or_create(
                        variant=variant,
                        minimum_quantity=quantity,
                        defaults={
                            "unit_price": (
                                variant.selling_price * Decimal(factor)
                            ).quantize(Decimal("0.01"))
                        },
                    )
        for i, (name, kind) in enumerate(
            (
                ("Weekend discoveries", "flash"),
                ("Everyday favourites", "featured"),
                ("Last pieces, great finds", "clearance"),
                ("New season preview", "standard"),
            )
        ):
            promo, _ = Promotion.objects.get_or_create(
                name=name,
                defaults={
                    "kind": kind,
                    "discount_type": "percentage",
                    "value": 10 + i * 5,
                    "scope": "product",
                    "starts_at": now - timedelta(days=2)
                    if i < 3
                    else now + timedelta(days=5),
                    "ends_at": now + timedelta(days=14 + i),
                    "priority": 100 + i,
                },
            )
            promo.products.add(*products[i * 4 : i * 4 + 4])
        for i, subject in enumerate(
            (
                "Your next favourite is here",
                "Weekend collection preview",
                "Seller packaging checklist",
            )
        ):
            m.Broadcast.objects.get_or_create(
                subject=subject,
                defaults={
                    "body": (
                        "Explore new arrivals and save your favourites. This "
                        "is sample campaign content for the demo store."
                    ),
                    "audience": "sellers" if i == 2 else "customers",
                    "channel": "in_app",
                    "scheduled_at": now + timedelta(days=i + 1),
                    "is_active": False,
                },
            )

    def support(self, now, admin, customers):
        topics = (
            (
                "Sizing advice before ordering",
                "Could you help me choose the right size?",
                (
                    "Please share your usual size and we will check the "
                    "product measurements."
                ),
            ),
            (
                "Update my delivery instructions",
                "Please ask the courier to call at the building entrance.",
                (
                    "We have noted your request. You can also follow "
                    "shipment updates in your account."
                ),
            ),
            (
                "Gift packaging enquiry",
                "Can you include a gift note with my order?",
                (
                    "We can ask the seller to include a note. Please send "
                    "the message you would like."
                ),
            ),
            (
                "Invoice copy request",
                "Where can I download my invoice?",
                "Open your order details and select Download invoice.",
            ),
            (
                "Product care information",
                "What is the best way to care for this item?",
                (
                    "Follow the care guide on the product page. We can "
                    "check any specific material questions with the seller."
                ),
            ),
        )
        for i, customer in enumerate(customers):
            subject, question, reply = topics[i % len(topics)]
            status = ("open", "in_progress", "waiting_customer", "resolved", "closed")[
                i % 5
            ]
            ticket, _ = SupportTicket.objects.get_or_create(
                customer=customer,
                subject=subject,
                defaults={
                    "assigned_to": admin,
                    "status": status,
                    "priority": "high" if i % 4 == 0 else "normal",
                    "resolved_at": now - timedelta(days=1)
                    if status in {"resolved", "closed"}
                    else None,
                },
            )
            SupportMessage.objects.get_or_create(
                ticket=ticket, author=customer, body=question
            )
            SupportMessage.objects.get_or_create(
                ticket=ticket, author=admin, body=reply
            )
            SupportTicketHistory.objects.get_or_create(
                ticket=ticket,
                status=status,
                actor=admin,
                note="Showcase support conversation",
            )

    def operations(self, now, currency, admin, sellers, customers, products):
        group, _ = Group.objects.get_or_create(name="delivery_partner")
        staff = []
        for i, name in enumerate(("Arjun Mehta", "Sara Khan", "Rohan Das")):
            first, last = name.split(" ")
            user, created = User.objects.get_or_create(
                email=f"courier{i + 1}@demo.animorax.local",
                defaults={"first_name": first, "last_name": last, "is_active": True},
            )
            if created:
                user.set_unusable_password()
                user.save(update_fields=("password",))
            user.groups.add(group)
            staff.append(user)
        shipments = (
            Shipment.objects.filter(
                seller_order__order__idempotency_key__startswith="demo-order-"
            )
            .exclude(status__in=("cancelled", "failed", "creating"))
            .select_related("seller_order__order")
            .order_by("created_at")[:24]
        )
        for i, shipment in enumerate(shipments):
            completed = shipment.status == "delivered"
            assignment, _ = m.DeliveryAssignment.objects.get_or_create(
                shipment=shipment,
                defaults={
                    "staff": staff[i % 3],
                    "assigned_by": admin,
                    "currency": currency,
                    "delivery_fee": Decimal("65"),
                    "completed_at": shipment.delivered_at if completed else None,
                    "cash_due": shipment.seller_order.grand_total,
                    "cash_collected_at": shipment.delivered_at if completed else None,
                },
            )
            m.DeliveryAssignmentEvent.objects.get_or_create(
                assignment=assignment,
                actor=admin,
                staff=assignment.staff,
                action="assigned",
                defaults={"note": "Demo route assignment"},
            )
            if completed:
                m.DeliveryAssignmentEvent.objects.get_or_create(
                    assignment=assignment,
                    actor=assignment.staff,
                    staff=assignment.staff,
                    action="completed",
                    defaults={"note": "Historical demo delivery completed"},
                )
        for i, user in enumerate(staff):
            collected = m.DeliveryAssignment.objects.filter(
                staff=user, cash_collected_at__isnull=False
            )
            from django.db.models import Sum

            cash = collected.aggregate(total=Sum("cash_due"))["total"] or Decimal("0")
            if cash:
                m.DeliveryCashRemittance.objects.get_or_create(
                    reference=f"SHOWCASE-REMIT-{i}",
                    defaults={
                        "staff": user,
                        "actor": admin,
                        "amount": cash,
                        "currency": currency,
                        "note": "Simulated cash deposit; demo only",
                    },
                )
        for i, seller in enumerate(sellers):
            warehouse = Warehouse.objects.filter(seller=seller, is_active=True).first()
            stock = (
                Inventory.objects.filter(
                    warehouse=warehouse,
                    on_hand_quantity__gte=5,
                    variant__is_active=True,
                    variant__product__status="approved",
                )
                .select_related("variant")
                .first()
            )
            if stock:
                for j in range(2):
                    create_pos_sale(
                        operator=admin,
                        warehouse=warehouse,
                        items=[{"variant": stock.variant, "quantity": Decimal("1")}],
                        cash_received=Decimal("100000"),
                        idempotency_key=f"showcase-pos:{seller.pk}:{j}",
                        customer=customers[(i + j) % len(customers)],
                    )
        source = products[0]
        product, _ = Product.objects.get_or_create(
            seller=source.seller,
            slug="showcase-everyday-planner",
            defaults={
                "category": source.category,
                "base_unit": source.base_unit,
                "name": "Everyday Planner - Printable Collection",
                "description": (
                    "A printable weekly planner, habit tracker and "
                    "shopping list. Includes a sample download for this "
                    "demo store."
                ),
                "short_description": (
                    "Make room for the things that matter. Instant digital download."
                ),
                "status": "approved",
            },
        )
        image = source.images.first()
        if image:
            ProductImage.objects.get_or_create(
                product=product,
                image_url=image.image_url,
                defaults={"alt_text": "Everyday planner digital collection"},
            )
        variant, _ = ProductVariant.objects.get_or_create(
            product=product,
            sku="SHOWCASE-PLANNER-DIGITAL",
            defaults={
                "mrp": Decimal("399"),
                "selling_price": Decimal("249"),
                "is_default": True,
                "requires_shipping": False,
            },
        )
        warehouse = Warehouse.objects.filter(
            seller=source.seller, is_active=True
        ).first()
        Inventory.objects.get_or_create(
            warehouse=warehouse, variant=variant, defaults={"on_hand_quantity": 1000}
        )
        key = "showcase/everyday-planner.zip"
        path = Path(settings.PRIVATE_MEDIA_ROOT) / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "Weekly planner.txt",
                    (
                        "EVERYDAY PLANNER\n\nThis week's "
                        "priorities:\n1.\n2.\n3.\n\nMonday:\nTuesday:\nWednesday:\nThur"
                        "sday:\nFriday:\nWeekend:\n\nShopping list:\n\nSample "
                        "digital product - AnimoraX demo store.\n"
                    ),
                )
                archive.writestr(
                    "Read me.txt",
                    (
                        "Personal-use demonstration file. No external services "
                        "or software required.\n"
                    ),
                )
        data = path.read_bytes()
        asset, _ = MediaAsset.objects.get_or_create(
            storage_key=key,
            defaults={
                "owner": source.seller,
                "purpose": "digital_product",
                "original_name": "everyday-planner.zip",
                "content_type": "application/zip",
                "expected_size": len(data),
                "size": len(data),
                "status": "clean",
                "sha256": hashlib.sha256(data).hexdigest(),
                "scan_reference": "locally-generated-demo-text-only",
                "expires_at": now + timedelta(days=3650),
                "uploaded_at": now,
                "scanned_at": now,
                "claimed_at": now,
                "claim_type": "digital_product",
                "claim_id": variant.pk,
            },
        )
        digital, _ = m.DigitalAsset.objects.get_or_create(
            variant=variant,
            defaults={"asset": asset, "title": "Everyday Planner printable collection"},
        )
        sale = create_pos_sale(
            operator=admin,
            warehouse=warehouse,
            items=[{"variant": variant, "quantity": Decimal("1")}],
            cash_received=Decimal("500"),
            idempotency_key="showcase-pos:digital",
            customer=customers[0],
        )
        item = sale.order.seller_orders.first().items.get(variant=variant)
        m.DigitalDownload.objects.get_or_create(
            order_item=item, digital_asset=digital, customer=customers[0]
        )

    def activity(self, now, currency, admin, customers):
        provider = PaymentProvider.objects.get(code="showcase-cash")
        for i, customer in enumerate(customers[:8]):
            topup, _ = m.WalletTopUp.objects.get_or_create(
                idempotency_key=f"showcase-topup:{customer.pk}",
                defaults={
                    "user": customer,
                    "provider": provider,
                    "amount": Decimal("500"),
                    "currency": currency,
                    "status": "paid",
                    "provider_order_id": f"DEMO-TOPUP-{i}",
                    "provider_payment_id": f"DEMO-CASH-TOPUP-{i}",
                },
            )
            wallet_change(
                user=customer,
                currency=currency,
                amount=topup.amount,
                kind="topup",
                reference=f"topup-{topup.pk}",
                reason="Simulated demo cash top-up",
                actor=admin,
            )
        for i, staff in enumerate(
            User.objects.filter(
                email__endswith="@demo.animorax.local", groups__name="delivery_partner"
            ).order_by("email")
        ):
            from apps.marketplace.delivery import balances

            minimum = m.BusinessSettings.objects.get(pk=1).delivery_minimum_withdrawal
            if balances(staff, currency)["earned"] >= minimum:
                m.DeliveryWithdrawal.objects.get_or_create(
                    idempotency_key=f"showcase-courier-withdraw:{staff.pk}",
                    defaults={
                        "staff": staff,
                        "amount": minimum,
                        "currency": currency,
                        "account_details": "Fictional account ending 0000",
                        "status": ("pending", "approved", "paid")[i % 3],
                        "reviewed_by": admin if i else None,
                        "note": "Simulated demo payout; no transfer initiated",
                        "payment_reference": f"DEMO-COURIER-PAYOUT-{i}"
                        if i == 2
                        else "",
                    },
                )
        for phrase, alternatives in (
            ("trainers", ["sneakers", "shoes"]),
            ("tee", ["t-shirt", "top"]),
            ("earbuds", ["headphones", "wireless audio"]),
            ("rucksack", ["backpack", "bag"]),
        ):
            SearchSynonym.objects.get_or_create(
                phrase=phrase, defaults={"alternatives": alternatives}
            )
        for i, query in enumerate(
            (
                "hoodie",
                "wireless",
                "linen",
                "sneakers",
                "backpack",
                "ceramic",
                "fitness",
                "planner",
            )
        ):
            event, _ = SearchQueryEvent.objects.get_or_create(
                query=query, defaults={"results_count": 2 + i}
            )
            # Stable keys make the sample history repeatable without fake traffic.
            if event.created_at >= now - timedelta(seconds=10):
                SearchQueryEvent.objects.filter(pk=event.pk).update(
                    created_at=now - timedelta(days=i, hours=3)
                )
        broadcast, _ = m.Broadcast.objects.get_or_create(
            subject="Welcome to your next discovery",
            defaults={
                "body": (
                    "Your favourites, order updates and shopping "
                    "inspiration are all in one place. Explore the latest "
                    "collections."
                ),
                "audience": "customers",
                "channel": "in_app",
                "scheduled_at": now - timedelta(days=3),
                "is_active": False,
                "started_at": now - timedelta(days=3),
                "completed_at": now - timedelta(days=3),
            },
        )
        template, _ = NotificationTemplate.objects.get_or_create(
            code="showcase_welcome",
            channel="in_app",
            defaults={
                "subject_template": "{{ subject }}",
                "body_template": "{{ body }}",
                "is_active": False,
            },
        )
        for customer in customers:
            if not m.BroadcastDelivery.objects.filter(
                broadcast=broadcast, user=customer
            ).exists():
                notification = Notification.objects.create(
                    user=customer,
                    template=template,
                    channel="in_app",
                    context={"demo": True},
                    subject=broadcast.subject,
                    body=broadcast.body,
                    status="sent",
                    sent_at=broadcast.completed_at,
                    provider_reference=f"showcase-in-app-{customer.pk}",
                )
                m.BroadcastDelivery.objects.create(
                    broadcast=broadcast, user=customer, notification=notification
                )

    def return_history(self, admin):
        from apps.finance.services import record_return_refund
        from apps.returns.models import ReturnRequest
        from apps.returns.services import (
            approve_return,
            create_return_request,
            mark_return_received,
            process_return_refund,
        )

        key = "showcase-return:completed-refund"
        if ReturnRequest.objects.filter(idempotency_key=key).exists():
            return
        sale = (
            m.PosSale.objects.filter(
                idempotency_key__startswith="showcase-pos:",
                order__seller_orders__items__product__category__return_policy__refund_allowed=True,
                order__seller_orders__items__product__category__return_policy__return_window_days__gt=0,
            )
            .exclude(idempotency_key="showcase-pos:digital")
            .order_by("idempotency_key")
            .first()
        )
        if not sale:
            return
        seller_order = sale.order.seller_orders.first()
        item = seller_order.items.first()
        requested, _ = create_return_request(
            customer=sale.order.user,
            seller_order=seller_order.pk,
            resolution="refund",
            reason="Item did not suit my needs",
            customer_note="Sample completed return for the showcase store.",
            items=[{"order_item": item.pk, "quantity": Decimal("1")}],
            evidence=[],
            idempotency_key=key,
        )
        approved = approve_return(
            return_request=requested, actor=admin, note="Demo return approved"
        )
        received = mark_return_received(return_request=approved, actor=admin)
        completed, _ = process_return_refund(
            return_request=received,
            actor=admin,
            idempotency_key="showcase-refund:completed",
            manual_reference="DEMO-REFUND-CASH-001",
        )
        record_return_refund(return_request=completed)
