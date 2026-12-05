# ruff: noqa: E501
"""Populate a development database with realistic marketplace demo data.

Orders, reviews, and returns are created through the public REST API (in
process) and the shipping services, so totals, reservations, stock, shipment
timelines, and ledgers follow the same business rules as real traffic.

Usage:
    python manage.py seed_demo_data            # safe to re-run
    python manage.py seed_demo_data --orders 80
"""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import SellerProfile
from apps.carts.models import Cart, CartItem
from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Brand,
    Category,
    CategoryAttribute,
    ReturnPolicy,
    TaxCategory,
)
from apps.checkout.models import Address
from apps.engagement.models import (
    ModerationStatus,
    Notification,
    NotificationTemplate,
    ProductReview,
    SellerReview,
    SupportMessage,
    SupportTicket,
)
from apps.inventory.models import Inventory, Warehouse
from apps.orders.models import (
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)
from apps.products.models import Product, ProductAttributeValue, ProductVariant
from apps.products.services.variants import create_variant, update_variant
from apps.promotions.models import Coupon, DiscountType
from apps.returns.models import ReturnRequest, ReturnStatusHistory
from apps.shipping.models import (
    Shipment,
    ShipmentTrackingEvent,
    ShippingProvider,
    ShippingServiceArea,
)
from apps.shipping.services.shipments import (
    apply_tracking_event,
    create_shipment,
    pack_seller_order,
)
from apps.storefront.models import HomepageSection, Wishlist, WishlistItem

DEMO_PASSWORD = "AnimoraX-Demo-2026!"
DEMO_DOMAIN = "demo.animorax.local"
LOCAL_VENDOR_EMAIL = "vendor@animorax.local"

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

TAXES = {
    # code: (name, rate, demo HSN/SAC code printed on invoices)
    "gst-5": ("GST 5%", "5.00", "2106"),
    "gst-12": ("GST 12%", "12.00", "6109"),
    "gst-18": ("GST 18%", "18.00", "8518"),
}

RETURN_POLICIES = {
    "returns-7": ("7-day replacement", 7, False, True),
    "returns-10": ("10-day returns", 10, True, True),
    "returns-30": ("30-day easy returns", 30, True, True),
    "non-returnable": ("Non-returnable", 0, False, False),
}

CATEGORIES = {
    # slug: (tax, return policy, commission %, description)
    "electronics": (
        "gst-18",
        "returns-7",
        "8.00",
        "Audio, wearables, and desk tech from verified electronics sellers.",
    ),
    "fashion": (
        "gst-12",
        "returns-30",
        "15.00",
        "Everyday wardrobe staples, outerwear, bags, and accessories.",
    ),
    "beauty": (
        "gst-18",
        "returns-10",
        "12.00",
        "Dermatologist-tested skincare, haircare, and fragrance.",
    ),
    "home": (
        "gst-12",
        "returns-10",
        "12.00",
        "Lighting, textiles, tableware, and furniture for calmer spaces.",
    ),
    "grocery": (
        "gst-5",
        "non-returnable",
        "6.00",
        "Pantry essentials, single-origin coffee, teas, and wholesome snacks.",
    ),
    "sports": (
        "gst-12",
        "returns-10",
        "10.00",
        "Training gear, recovery tools, and court essentials.",
    ),
}

BRANDS = {
    "volta": ("Volta", "Power and charging accessories engineered in Bengaluru."),
    "auralis": ("Auralis", "Tuned audio for commutes, desks, and living rooms."),
    "kinetic-labs": ("Kinetic Labs", "Precision peripherals and smart wearables."),
    "lumen-and-co": ("Lumen & Co.", "Considered lighting and imaging products."),
    "indigo-row": ("Indigo Row", "Denim and cotton essentials, cut in Tiruppur."),
    "urban-weave": ("Urban Weave", "Modern wardrobe staples and accessories."),
    "petal-and-dew": ("Petal & Dew", "Botanical skincare with clean formulations."),
    "dermaroot": ("Dermaroot", "Clinical, fragrance-free skin and hair care."),
    "terra-home": ("Terra Home", "Handcrafted ceramics, textiles, and decor."),
    "oakline": ("Oakline", "Solid-wood furniture and timeless accents."),
    "himgiri-farms": ("Himgiri Farms", "Small-batch pantry staples from the hills."),
    "bean-theory": ("Bean Theory", "Single-origin coffee and tea, roasted weekly."),
    "peakform": ("Peakform", "Strength and recovery equipment for home gyms."),
    "rally-pro": ("Rally Pro", "Court, field, and running essentials."),
}

SELLERS = [
    # email, first, last, store name, slug, city, state, pin, categories
    (
        LOCAL_VENDOR_EMAIL,
        "Rohan",
        "Mehta",
        "Circuit House Electronics",
        "circuit-house",
        "Bengaluru",
        "Karnataka",
        "560034",
        ("electronics",),
    ),
    (
        "seller@animorax.local",
        "Kavya",
        "Iyer",
        "Loom & Thread",
        "loom-and-thread",
        "Tiruppur",
        "Tamil Nadu",
        "641604",
        ("fashion",),
    ),
    (
        f"glowbotanica@{DEMO_DOMAIN}",
        "Sana",
        "Qureshi",
        "Glow Botanica",
        "glow-botanica",
        "Mumbai",
        "Maharashtra",
        "400050",
        ("beauty",),
    ),
    (
        f"nestliving@{DEMO_DOMAIN}",
        "Arjun",
        "Bhatia",
        "Nest Living",
        "nest-living",
        "Jaipur",
        "Rajasthan",
        "302017",
        ("home",),
    ),
    (
        f"harvestpantry@{DEMO_DOMAIN}",
        "Meera",
        "Nair",
        "Harvest Pantry",
        "harvest-pantry",
        "Kochi",
        "Kerala",
        "682024",
        ("grocery",),
    ),
    (
        f"strideathletics@{DEMO_DOMAIN}",
        "Vikram",
        "Singh",
        "Stride Athletics",
        "stride-athletics",
        "Ludhiana",
        "Punjab",
        "141001",
        ("sports",),
    ),
]

CUSTOMERS = [
    # first, last, city, state, pin, street
    ("Aarav", "Sharma", "New Delhi", "Delhi", "110017", "B-42, Saket"),
    ("Priya", "Patel", "Ahmedabad", "Gujarat", "380015", "14 Satellite Road"),
    (
        "Ishaan",
        "Reddy",
        "Hyderabad",
        "Telangana",
        "500081",
        "Flat 702, Madhapur Heights",
    ),
    ("Ananya", "Gupta", "Lucknow", "Uttar Pradesh", "226010", "3/118 Gomti Nagar"),
    ("Kabir", "Malhotra", "Mumbai", "Maharashtra", "400053", "21 Andheri West Lane"),
    ("Diya", "Krishnan", "Chennai", "Tamil Nadu", "600020", "8 Adyar Main Road"),
    ("Vivaan", "Joshi", "Pune", "Maharashtra", "411038", "Kothrud, Paud Road 55"),
    ("Saanvi", "Das", "Kolkata", "West Bengal", "700019", "17 Ballygunge Place"),
    (
        "Reyansh",
        "Kulkarni",
        "Bengaluru",
        "Karnataka",
        "560038",
        "302 Indiranagar 12th Main",
    ),
    ("Myra", "Chatterjee", "Kolkata", "West Bengal", "700091", "CF-210 Salt Lake"),
    ("Aditya", "Verma", "Jaipur", "Rajasthan", "302021", "45 Vaishali Nagar"),
    ("Anika", "Menon", "Kochi", "Kerala", "682020", "Panampilly Nagar 9"),
    ("Arnav", "Saxena", "Indore", "Madhya Pradesh", "452010", "112 Vijay Nagar"),
    ("Kiara", "Fernandes", "Panaji", "Goa", "403001", "6 Fontainhas Street"),
    ("Dhruv", "Agarwal", "Chandigarh", "Chandigarh", "160022", "House 1187, Sector 22"),
    (
        "Navya",
        "Pillai",
        "Thiruvananthapuram",
        "Kerala",
        "695010",
        "TC 14/220 Vazhuthacaud",
    ),
]

# slug suffix -> brand, weight kg, short description, description, specs
PRODUCTS = {
    # Electronics -------------------------------------------------------
    "arc-bluetooth-speaker": (
        "auralis",
        "0.620",
        "360° sound, 20-hour battery, and IPX7 splash resistance.",
        "A compact speaker with a 360° passive radiator that fills a room without "
        "distortion. Pair two for stereo, take it into the shower thanks to IPX7 "
        "protection, and get a full day of playback from a single USB-C charge.",
        {
            "Battery life": "20 hours",
            "Connectivity": "Bluetooth 5.3",
            "Warranty": "1 year",
        },
    ),
    "beam-portable-projector": (
        "lumen-and-co",
        "1.150",
        "Full HD native projection with built-in streaming and autofocus.",
        "Project a 120-inch picture on any wall with automatic keystone and autofocus. "
        "A built-in 10 W speaker, HDMI and USB-C inputs, and a two-hour battery make "
        "movie nights possible anywhere.",
        {
            "Resolution": "1920 × 1080",
            "Brightness": "550 ANSI lumens",
            "Warranty": "1 year",
        },
    ),
    "flow-wireless-mouse": (
        "kinetic-labs",
        "0.110",
        "Silent clicks, 4000 DPI tracking, and three-device switching.",
        "An ergonomic mouse with near-silent switches and a magnetic scroll wheel. "
        "Switch between laptop, tablet, and desktop with one button; a one-minute "
        "charge gives three hours of use.",
        {
            "DPI": "Up to 4000",
            "Connectivity": "Bluetooth + 2.4 GHz",
            "Warranty": "2 years",
        },
    ),
    "halo-desk-lamp": (
        "lumen-and-co",
        "1.300",
        "Flicker-free LED with five colour temperatures and a USB charging port.",
        "A weighted aluminium lamp with an adjustable arm, touch dimming, and five "
        "colour temperatures from warm 2700 K to daylight 6500 K. The base hides a "
        "USB-A port for your phone.",
        {
            "Colour temperature": "2700–6500 K",
            "Power": "12 W LED",
            "Warranty": "2 years",
        },
    ),
    "link-usb-c-hub": (
        "volta",
        "0.090",
        "7-in-1 hub with 4K HDMI, 100 W pass-through, and SD card reader.",
        "Turn one USB-C port into seven: 4K 60 Hz HDMI, two USB-A 3.2 ports, SD and "
        "microSD readers, gigabit Ethernet, and 100 W power delivery pass-through.",
        {"Ports": "7", "Video output": "4K @ 60 Hz", "Warranty": "1 year"},
    ),
    "nova-mechanical-keyboard": (
        "kinetic-labs",
        "0.880",
        "Hot-swappable 75% keyboard with tactile switches and white backlight.",
        "A gasket-mounted 75% layout with pre-lubed tactile switches, PBT keycaps, and "
        "hot-swappable sockets. Connects over USB-C, Bluetooth, or 2.4 GHz.",
        {
            "Layout": "75% (84 keys)",
            "Switches": "Tactile, hot-swappable",
            "Warranty": "1 year",
        },
    ),
    "orbit-smart-watch": (
        "kinetic-labs",
        "0.090",
        "AMOLED smartwatch with SpO2, GPS, and 10-day battery life.",
        "Track workouts with built-in GPS, monitor heart rate and SpO2 around the "
        "clock, and take calls from your wrist. The 1.43-inch AMOLED display stays "
        "readable in direct sunlight.",
        {
            "Display": '1.43" AMOLED',
            "Battery life": "Up to 10 days",
            "Warranty": "1 year",
        },
    ),
    "pulse-wireless-headphones": (
        "auralis",
        "0.260",
        "Hybrid ANC over-ear headphones with 40-hour battery.",
        "Hybrid active noise cancellation quietens flights and open offices, while "
        "40 mm drivers deliver a warm, detailed sound. Fold flat, fast-charge for "
        "five hours of playback in ten minutes.",
        {
            "Battery life": "40 hours (ANC on)",
            "Noise cancellation": "Hybrid ANC",
            "Warranty": "1 year",
        },
    ),
    "snap-instant-camera": (
        "lumen-and-co",
        "0.480",
        "Instant film camera with auto exposure and selfie mirror.",
        "Point, shoot, and hold a credit-card-sized print in seconds. Automatic "
        "exposure, a close-up lens, and a selfie mirror make every shot easy.",
        {
            "Film format": "Mini instant film",
            "Power": "2 × AA batteries",
            "Warranty": "1 year",
        },
    ),
    "volt-power-bank": (
        "volta",
        "0.340",
        "20,000 mAh power bank with 65 W USB-C PD for laptops.",
        "Charge a laptop, phone, and earbuds at once. A 65 W USB-C port tops up most "
        "ultrabooks and the built-in display shows exact remaining charge.",
        {"Capacity": "20,000 mAh", "Max output": "65 W USB-C PD", "Warranty": "1 year"},
    ),
    # Fashion -----------------------------------------------------------
    "canvas-weekender-bag": (
        "urban-weave",
        "1.100",
        "Waxed-canvas weekender with leather trims and shoe pocket.",
        "A 40-litre weekender in water-resistant waxed canvas with full-grain leather "
        "handles, a separate shoe compartment, and a trolley sleeve.",
        {
            "Material": "Waxed cotton canvas",
            "Capacity": "40 litres",
            "Care": "Spot clean",
        },
    ),
    "classic-aviator-sunglasses": (
        "urban-weave",
        "0.120",
        "Polarised aviators with UV400 protection and metal frame.",
        "Lightweight metal aviators with polarised lenses that cut glare on the road "
        "and by the water. Comes with a hard case and microfibre pouch.",
        {
            "Lens": "Polarised, UV400",
            "Frame": "Stainless steel",
            "Care": "Wipe with microfibre",
        },
    ),
    "essential-cotton-shirt": (
        "indigo-row",
        "0.300",
        "Breathable 100% cotton oxford shirt in a regular fit.",
        "A wardrobe workhorse in soft-washed oxford cotton. Button-down collar, "
        "curved hem that works tucked or untucked, and mother-of-pearl buttons.",
        {
            "Material": "100% cotton oxford",
            "Fit": "Regular",
            "Care": "Machine wash cold",
        },
    ),
    "everyday-classic-sneakers": (
        "urban-weave",
        "0.850",
        "Minimal leather sneakers with cushioned rubber sole.",
        "Clean full-grain leather uppers on a stitched rubber cupsole. A cushioned "
        "footbed and padded collar make them easy to wear all day.",
        {
            "Upper": "Full-grain leather",
            "Sole": "Stitched rubber cupsole",
            "Care": "Wipe clean",
        },
    ),
    "lightweight-bomber-jacket": (
        "indigo-row",
        "0.700",
        "Water-repellent bomber with ribbed cuffs and utility pocket.",
        "A light, water-repellent shell with a soft mesh lining that layers easily "
        "through monsoon and winter evenings. Ribbed collar, cuffs, and hem.",
        {
            "Material": "Recycled polyester shell",
            "Fit": "Regular",
            "Care": "Machine wash cold",
        },
    ),
    "minimal-leather-wallet": (
        "urban-weave",
        "0.090",
        "Slim bifold in vegetable-tanned leather with RFID blocking.",
        "A slim bifold that holds eight cards and folded notes without the bulk. "
        "Vegetable-tanned leather develops a rich patina over time.",
        {
            "Material": "Vegetable-tanned leather",
            "Card slots": "8",
            "Care": "Condition yearly",
        },
    ),
    "premium-everyday-tote": (
        "urban-weave",
        "0.650",
        "Structured tote with laptop sleeve and zip pocket.",
        "A structured tote that fits a 14-inch laptop, water bottle, and lunch. The "
        "padded sleeve and inner zip pocket keep essentials organised.",
        {"Material": "Coated canvas", "Laptop size": 'Up to 14"', "Care": "Spot clean"},
    ),
    "relaxed-denim-jacket": (
        "indigo-row",
        "0.900",
        "Rigid-denim trucker jacket in a relaxed fit.",
        "A classic trucker jacket in 13 oz rigid denim that softens beautifully "
        "with wear. Relaxed through the body for easy layering.",
        {"Material": "13 oz cotton denim", "Fit": "Relaxed", "Care": "Wash inside out"},
    ),
    "soft-knit-cardigan": (
        "indigo-row",
        "0.450",
        "Cotton-blend cardigan with horn-effect buttons.",
        "A mid-weight knit in a cotton and merino blend, soft enough to wear over a "
        "tee and smart enough for the office.",
        {"Material": "70% cotton, 30% merino", "Fit": "Regular", "Care": "Hand wash"},
    ),
    "tailored-straight-trousers": (
        "indigo-row",
        "0.500",
        "Stretch twill trousers with a straight leg.",
        "Tailored trousers in a stretch cotton twill that keep their crease through a "
        "long day. Straight leg, half-elastic waistband for comfort.",
        {
            "Material": "98% cotton, 2% elastane",
            "Fit": "Straight",
            "Care": "Machine wash cold",
        },
    ),
    # Beauty ------------------------------------------------------------
    "botanical-face-mist": (
        "petal-and-dew",
        "0.150",
        "Rose and cucumber facial mist that refreshes and sets makeup.",
        "An alcohol-free mist of rose water, cucumber extract, and niacinamide that "
        "hydrates instantly and helps makeup settle.",
        {
            "Volume": "100 ml",
            "Skin type": "All skin types",
            "Key ingredients": "Rose water, niacinamide",
        },
    ),
    "clarifying-clay-mask": (
        "dermaroot",
        "0.180",
        "Kaolin and bentonite mask that draws out excess oil.",
        "A weekly mask with kaolin, bentonite, and 2% salicylic acid to unclog pores "
        "and calm shine without stripping the skin.",
        {
            "Volume": "100 g",
            "Skin type": "Oily, combination",
            "Key ingredients": "Kaolin, salicylic acid",
        },
    ),
    "daily-hydration-serum": (
        "dermaroot",
        "0.090",
        "Multi-weight hyaluronic acid serum for plump, dewy skin.",
        "Five molecular weights of hyaluronic acid with panthenol hydrate every layer "
        "of skin. Lightweight and fragrance-free for morning and night.",
        {
            "Volume": "30 ml",
            "Skin type": "All skin types",
            "Key ingredients": "Hyaluronic acid, panthenol",
        },
    ),
    "gentle-gel-cleanser": (
        "dermaroot",
        "0.220",
        "pH-balanced gel cleanser that won't strip the skin barrier.",
        "A low-foam gel with ceramides and glycerin that removes sunscreen and "
        "everyday grime while keeping skin soft.",
        {
            "Volume": "150 ml",
            "Skin type": "Normal to oily",
            "Key ingredients": "Ceramides, glycerin",
        },
    ),
    "mineral-spf-50-sunscreen": (
        "petal-and-dew",
        "0.090",
        "Zinc-based SPF 50 PA++++ with no white cast.",
        "A sheer mineral sunscreen that blends into Indian skin tones without a cast. "
        "Water-resistant for 80 minutes and gentle on sensitive skin.",
        {
            "Volume": "50 g",
            "Protection": "SPF 50, PA++++",
            "Key ingredients": "Zinc oxide",
        },
    ),
    "nourishing-body-lotion": (
        "petal-and-dew",
        "0.330",
        "Shea and oat body lotion for 48-hour moisture.",
        "A fast-absorbing lotion with shea butter and colloidal oat that soothes dry, "
        "itchy skin through the day.",
        {
            "Volume": "300 ml",
            "Skin type": "Dry skin",
            "Key ingredients": "Shea butter, colloidal oat",
        },
    ),
    "overnight-renewal-cream": (
        "dermaroot",
        "0.110",
        "Retinal night cream that smooths texture while you sleep.",
        "Encapsulated retinal with squalane and peptides refines texture and fine "
        "lines overnight, with less irritation than traditional retinol.",
        {
            "Volume": "50 ml",
            "Skin type": "Normal, dry",
            "Key ingredients": "Retinal, peptides",
        },
    ),
    "repair-hair-mask": (
        "petal-and-dew",
        "0.260",
        "Bond-repair mask for dry, colour-treated hair.",
        "A rich mask with argan oil, keratin, and bond-building amino acids that "
        "restores softness and shine in five minutes.",
        {
            "Volume": "200 ml",
            "Hair type": "Dry, damaged",
            "Key ingredients": "Argan oil, keratin",
        },
    ),
    "signature-eau-de-parfum": (
        "petal-and-dew",
        "0.300",
        "Warm floral EDP with jasmine, saffron, and sandalwood.",
        "Opens bright with bergamot and saffron, settles into Indian jasmine, and "
        "dries down to creamy Mysore-style sandalwood. Lasts 8+ hours.",
        {
            "Volume": "100 ml",
            "Fragrance family": "Warm floral",
            "Longevity": "8+ hours",
        },
    ),
    "velvet-matte-lip-colour": (
        "petal-and-dew",
        "0.030",
        "Transfer-proof liquid lipstick with a soft matte finish.",
        "Highly pigmented colour in one swipe that stays put through meals without "
        "drying lips, thanks to vitamin E and jojoba oil.",
        {
            "Volume": "4.5 ml",
            "Finish": "Soft matte",
            "Key ingredients": "Vitamin E, jojoba",
        },
    ),
    # Home --------------------------------------------------------------
    "ambient-table-lamp": (
        "terra-home",
        "1.800",
        "Ceramic table lamp with linen shade and warm glow.",
        "A hand-glazed ceramic base topped with a natural linen drum shade. Uses an "
        "E27 bulb and an inline dimmer for warm, layered lighting.",
        {"Material": "Ceramic, linen", "Height": "48 cm", "Bulb": "E27 (not included)"},
    ),
    "arch-wall-mirror": (
        "oakline",
        "6.500",
        "Arched mirror with solid mango-wood frame.",
        "A statement arch mirror framed in solid mango wood with a natural oil finish. "
        "Hangs vertically in hallways and bedrooms.",
        {
            "Material": "Mango wood, glass",
            "Dimensions": "90 × 60 cm",
            "Care": "Dry cloth only",
        },
    ),
    "cotton-throw-blanket": (
        "terra-home",
        "0.900",
        "Handloom cotton throw with tasselled edges.",
        "Woven on handlooms in Panipat from soft, breathable cotton. Light enough for "
        "Indian summers, cosy enough for AC evenings.",
        {
            "Material": "100% cotton",
            "Dimensions": "130 × 170 cm",
            "Care": "Machine wash gentle",
        },
    ),
    "handwoven-storage-basket": (
        "terra-home",
        "0.700",
        "Seagrass storage basket with handles, set of two.",
        "Handwoven seagrass baskets for laundry, toys, or plants. Sturdy handles and "
        "a nesting design make them easy to store.",
        {"Material": "Seagrass", "Set": "2 baskets", "Care": "Wipe with damp cloth"},
    ),
    "linen-cushion-cover-set": (
        "terra-home",
        "0.500",
        "Stonewashed linen cushion covers, set of four.",
        "Relaxed, stonewashed linen covers with hidden zips in four earthy tones. "
        "They get softer with every wash.",
        {"Material": "100% linen", "Cover size": "45 × 45 cm", "Set": "4 covers"},
    ),
    "minimal-wall-clock": (
        "oakline",
        "0.800",
        "Silent-sweep wall clock with oak face.",
        "A 30 cm oak-veneer clock with a silent sweep movement, so there's no ticking "
        "in bedrooms or studies.",
        {"Material": "Oak veneer", "Diameter": "30 cm", "Power": "1 × AA battery"},
    ),
    "oak-bedside-table": (
        "oakline",
        "9.000",
        "Solid oak bedside table with soft-close drawer.",
        "Made from solid oak with mortise-and-tenon joinery, a soft-close drawer, and "
        "an open shelf for books. Arrives fully assembled.",
        {
            "Material": "Solid oak",
            "Dimensions": "45 × 40 × 55 cm",
            "Assembly": "Pre-assembled",
        },
    ),
    "scented-soy-candle": (
        "terra-home",
        "0.400",
        "Hand-poured soy candle in sandalwood and vetiver.",
        "A clean-burning soy wax candle with a cotton wick, scented with sandalwood, "
        "vetiver, and a hint of cardamom. Burns for about 45 hours.",
        {
            "Wax": "Natural soy",
            "Burn time": "45 hours",
            "Fragrance": "Sandalwood & vetiver",
        },
    ),
    "stoneware-dinner-set": (
        "terra-home",
        "5.200",
        "16-piece reactive-glaze stoneware dinner set for four.",
        "Four dinner plates, quarter plates, bowls, and mugs in a speckled reactive "
        "glaze. Microwave and dishwasher safe.",
        {
            "Material": "Stoneware",
            "Pieces": "16",
            "Care": "Microwave & dishwasher safe",
        },
    ),
    "textured-ceramic-vase": (
        "terra-home",
        "1.100",
        "Hand-thrown ceramic vase with ribbed texture.",
        "Thrown by artisans in Khurja and finished in a matte sand glaze. Watertight "
        "for fresh stems or beautiful on its own.",
        {"Material": "Ceramic", "Height": "28 cm", "Care": "Hand wash"},
    ),
    # Grocery -----------------------------------------------------------
    "artisan-dark-chocolate": (
        "himgiri-farms",
        "0.100",
        "70% single-origin dark chocolate from Idukki cacao.",
        "Bean-to-bar chocolate made from fermented Idukki cacao with notes of red "
        "berries and roasted nuts. Just cacao and cane sugar.",
        {"Net weight": "100 g", "Cocoa": "70%", "Shelf life": "12 months"},
    ),
    "cold-pressed-olive-oil": (
        "himgiri-farms",
        "1.050",
        "Extra virgin olive oil, cold pressed, first harvest.",
        "A fruity, peppery extra virgin olive oil from early-harvest olives, cold "
        "pressed within hours of picking. Ideal for dressings and finishing.",
        {"Net volume": "1 litre", "Grade": "Extra virgin", "Shelf life": "18 months"},
    ),
    "himalayan-pink-salt": (
        "himgiri-farms",
        "1.000",
        "Unrefined Himalayan pink rock salt, fine grain.",
        "Mineral-rich rock salt, stone-ground to a fine grain for everyday cooking "
        "and seasoning at the table.",
        {"Net weight": "1 kg", "Grain": "Fine", "Shelf life": "36 months"},
    ),
    "natural-peanut-butter": (
        "himgiri-farms",
        "0.520",
        "Crunchy peanut butter with no added sugar or oil.",
        "Made from just roasted peanuts and a pinch of salt. High in protein, no "
        "palm oil, no added sugar.",
        {"Net weight": "500 g", "Protein": "28 g per 100 g", "Shelf life": "9 months"},
    ),
    "organic-green-tea": (
        "bean-theory",
        "0.120",
        "Certified organic whole-leaf green tea from Darjeeling.",
        "Whole leaves from a certified organic Darjeeling estate with a fresh, grassy "
        "cup and gentle sweetness. Makes about 50 cups.",
        {"Net weight": "100 g", "Origin": "Darjeeling", "Shelf life": "18 months"},
    ),
    "premium-basmati-rice": (
        "himgiri-farms",
        "5.000",
        "Aged extra-long-grain basmati rice, 5 kg.",
        "Aged for 24 months for fluffy, separate grains that elongate up to twice "
        "their length when cooked. Perfect for biryani and pulao.",
        {"Net weight": "5 kg", "Ageing": "24 months", "Shelf life": "24 months"},
    ),
    "raw-forest-honey": (
        "himgiri-farms",
        "0.560",
        "Unprocessed wild forest honey from the Western Ghats.",
        "Collected by tribal cooperatives, raw, unheated, and unfiltered to preserve "
        "natural enzymes and pollen. Crystallisation is natural.",
        {"Net weight": "500 g", "Origin": "Western Ghats", "Shelf life": "24 months"},
    ),
    "roasted-almond-mix": (
        "himgiri-farms",
        "0.420",
        "Dry-roasted almonds, cashews, and cranberries.",
        "A crunchy, lightly salted mix of dry-roasted California almonds, cashews, "
        "and tart cranberries for snacking on the go.",
        {"Net weight": "400 g", "Roast": "Dry roasted", "Shelf life": "6 months"},
    ),
    "single-origin-coffee": (
        "bean-theory",
        "0.260",
        "Medium-roast Chikmagalur arabica, whole bean or ground.",
        "Shade-grown arabica from a single Chikmagalur estate with notes of cocoa, "
        "jaggery, and orange peel. Roasted to order every week.",
        {"Net weight": "250 g", "Roast": "Medium", "Origin": "Chikmagalur, Karnataka"},
    ),
    "wholegrain-breakfast-oats": (
        "himgiri-farms",
        "1.020",
        "Rolled wholegrain oats, high fibre, 1 kg.",
        "Thick-cut rolled oats for porridge, overnight oats, and baking. 100% whole "
        "grain with no additives.",
        {"Net weight": "1 kg", "Fibre": "10 g per 100 g", "Shelf life": "9 months"},
    ),
    # Sports ------------------------------------------------------------
    "adjustable-dumbbell-set": (
        "peakform",
        "20.000",
        "Adjustable dumbbells, 2–20 kg each, with quick-change dial.",
        "Replace 15 pairs of dumbbells with one compact set. Turn the dial to switch "
        "weight in two-kilogram steps in under three seconds.",
        {
            "Weight range": "2–20 kg per dumbbell",
            "Increments": "2 kg",
            "Warranty": "2 years",
        },
    ),
    "all-court-basketball": (
        "rally-pro",
        "0.650",
        "Size 7 composite-leather basketball for indoor and outdoor play.",
        "Deep channels and a tacky composite cover give reliable grip on wooden "
        "floors and outdoor concrete alike.",
        {
            "Ball size": "7 (official)",
            "Material": "Composite leather",
            "Use": "Indoor / outdoor",
        },
    ),
    "foam-recovery-roller": (
        "peakform",
        "0.700",
        "High-density textured foam roller for deep tissue release.",
        "A multi-density grid surface that mimics a therapist's hands for tight "
        "calves, quads, and upper back after training.",
        {"Length": "33 cm", "Density": "High", "Warranty": "1 year"},
    ),
    "insulated-sports-bottle": (
        "rally-pro",
        "0.400",
        "Double-wall steel bottle, cold 24 h / hot 12 h.",
        "Vacuum-insulated stainless steel with a leak-proof sport cap. Keeps water "
        "cold through long matches and fits standard cup holders.",
        {
            "Capacity": "750 ml",
            "Insulation": "Cold 24 h, hot 12 h",
            "Material": "18/8 stainless steel",
        },
    ),
    "lightweight-gym-duffel": (
        "rally-pro",
        "0.800",
        "35 L gym duffel with ventilated shoe compartment.",
        "A water-resistant duffel with a ventilated shoe pocket, wet-dry pouch, and "
        "padded shoulder strap. Folds flat when not in use.",
        {
            "Capacity": "35 litres",
            "Material": "Ripstop polyester",
            "Warranty": "1 year",
        },
    ),
    "performance-yoga-mat": (
        "peakform",
        "1.800",
        "6 mm natural-rubber yoga mat with alignment lines.",
        "Natural tree rubber with a PU top layer for grip even in sweaty sessions. "
        "Laser-etched alignment lines help with posture.",
        {
            "Thickness": "6 mm",
            "Material": "Natural rubber, PU",
            "Dimensions": "183 × 68 cm",
        },
    ),
    "professional-badminton-set": (
        "rally-pro",
        "0.900",
        "Two graphite rackets, three feather shuttles, and a cover.",
        "Lightweight graphite rackets pre-strung at 24 lbs with three tournament-"
        "grade feather shuttlecocks and a full-length cover.",
        {
            "Rackets": "2 × graphite, 85 g",
            "Shuttles": "3 × feather",
            "Warranty": "6 months",
        },
    ),
    "quick-dry-training-tee": (
        "peakform",
        "0.180",
        "Moisture-wicking training tee with anti-odour finish.",
        "A lightweight performance tee that dries fast, stretches four ways, and "
        "stays fresh through back-to-back sessions.",
        {
            "Material": "88% polyester, 12% elastane",
            "Fit": "Athletic",
            "Care": "Machine wash cold",
        },
    ),
    "running-waist-belt": (
        "rally-pro",
        "0.090",
        'Bounce-free running belt that fits phones up to 6.8".',
        "A stretchy, sweat-resistant belt with a zip pocket and key clip that stays "
        "put on long runs.",
        {
            "Fits phones": 'Up to 6.8"',
            "Material": "Lycra blend",
            "Warranty": "6 months",
        },
    ),
    "training-resistance-bands": (
        "peakform",
        "0.500",
        "Set of five latex-free resistance bands with door anchor.",
        "Five colour-coded bands from 5 to 50 kg resistance, plus handles, ankle "
        "straps, and a door anchor for a full-body routine at home.",
        {"Resistance": "5–50 kg", "Pieces": "11", "Warranty": "1 year"},
    ),
}

# Product slug suffix -> list of (size label, price delta)
APPAREL_SIZES = ["S", "M", "L", "XL"]
SHOE_SIZES = ["UK 6", "UK 7", "UK 8", "UK 9", "UK 10"]
SIZED_PRODUCTS = {
    "essential-cotton-shirt": APPAREL_SIZES,
    "lightweight-bomber-jacket": APPAREL_SIZES,
    "relaxed-denim-jacket": APPAREL_SIZES,
    "soft-knit-cardigan": APPAREL_SIZES,
    "tailored-straight-trousers": ["30", "32", "34", "36"],
    "quick-dry-training-tee": APPAREL_SIZES,
    "everyday-classic-sneakers": SHOE_SIZES,
}

REVIEW_TEMPLATES = {
    5: [
        (
            "Exceeded expectations",
            "Quality is excellent and it arrived well packed. Totally worth the price.",
        ),
        ("Love it", "Using it every day now. Looks even better than the photos."),
        (
            "Highly recommend",
            "Second time ordering from this seller. Consistent quality and fast delivery.",
        ),
        ("Perfect", "Exactly as described. Delivery was a day earlier than estimated."),
        (
            "Great value",
            "Compared a few options and this one is clearly the best for the money.",
        ),
    ],
    4: [
        (
            "Very good",
            "Really happy with it. Packaging could be a little more eco-friendly.",
        ),
        (
            "Solid purchase",
            "Good build quality. Took a day longer than expected but no complaints.",
        ),
        (
            "Nice, minor nitpick",
            "Works well. Colour is slightly different from the photo but still nice.",
        ),
        ("Good quality", "Does what it promises. Would buy again at this price."),
    ],
    3: [
        ("It's okay", "Decent for the price, but I expected a bit more finish."),
        ("Average", "Not bad, not great. Delivery was quick though."),
    ],
    2: [
        (
            "Not for me",
            "Quality felt lower than expected. Customer support was helpful though.",
        ),
    ],
}

SELLER_REVIEW_BODIES = [
    "Quick dispatch and careful packaging.",
    "Seller answered my question within an hour.",
    "Great communication and genuine products.",
    "Smooth experience, will buy again.",
    "Delivery was on time and the item was well protected.",
]

SUPPORT_TICKETS = [
    (
        "Can I change my delivery address?",
        "I placed an order this morning and moved last week. Can the address be updated before dispatch?",
    ),
    (
        "Invoice needed for office reimbursement",
        "Please share a GST invoice for my recent order. I need it for reimbursement.",
    ),
    (
        "Item size exchange",
        "The jacket fits a little small. What's the fastest way to exchange it for the next size?",
    ),
    (
        "Payment debited but order not visible",
        "My bank shows a debit but I cannot see the order in my account.",
    ),
]


class Command(BaseCommand):
    help = "Seed realistic marketplace demo data for local development."

    def add_arguments(self, parser):
        parser.add_argument("--orders", type=int, default=60)
        parser.add_argument("--seed", type=int, default=2026)
        parser.add_argument(
            "--allow-production",
            action="store_true",
            help="Allow running when DEBUG is false (never do this on real data).",
        )

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        if not settings.DEBUG and not options["allow_production"]:
            raise CommandError("Refusing to seed demo data while DEBUG is false.")
        self.rng = random.Random(options["seed"])
        self.now = timezone.now()
        self.User = get_user_model()

        with transaction.atomic():
            self.seed_reference_data()
            self.sellers = self.seed_sellers()
            self.seed_catalogue()
            from apps.common.demo_artwork import refresh_demo_artwork

            refresh_demo_artwork()
            self.seed_shipping_and_coupons()
            self.seed_homepage()
            self.customers = self.seed_customers()

        existing = Order.objects.filter(user__in=self.customers).count()
        if existing >= options["orders"]:
            self.stdout.write("Demo orders already exist; skipping order history.")
        else:
            self.seed_orders(options["orders"], start=existing)
            self.seed_wishlists()
            if not SupportTicket.objects.filter(customer__in=self.customers).exists():
                self.seed_support()
        self.summary()

    # ------------------------------------------------------------------
    # Catalogue
    # ------------------------------------------------------------------
    def seed_reference_data(self):
        self.taxes = {
            code: TaxCategory.objects.update_or_create(
                code=code, defaults={"name": name, "rate": rate, "hsn_code": hsn}
            )[0]
            for code, (name, rate, hsn) in TAXES.items()
        }
        self.policies = {
            code: ReturnPolicy.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "return_window_days": days,
                    "refund_allowed": refund,
                    "replacement_allowed": replacement,
                },
            )[0]
            for code, (name, days, refund, replacement) in RETURN_POLICIES.items()
        }
        for order, (slug, (tax, policy, commission, description)) in enumerate(
            CATEGORIES.items()
        ):
            Category.objects.filter(slug=slug, parent__isnull=True).update(
                tax_category=self.taxes[tax],
                return_policy=self.policies[policy],
                commission_rate=commission,
                description=description,
                sort_order=order,
            )
        self.brands = {
            slug: Brand.objects.update_or_create(
                slug=slug,
                defaults={"name": name, "description": description, "sort_order": i},
            )[0]
            for i, (slug, (name, description)) in enumerate(BRANDS.items())
        }

    def seed_sellers(self):
        seller_group = Group.objects.get(name="seller")
        sellers = {}
        for (
            email,
            first,
            last,
            store,
            slug,
            city,
            state,
            pin,
            categories,
        ) in SELLERS:
            user, created = self.User.objects.get_or_create(
                email=email,
                defaults={"first_name": first, "last_name": last, "is_active": True},
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            user.groups.add(seller_group)
            profile = SellerProfile.objects.filter(user=user).first()
            profile_fields = {
                "store_name": store,
                "store_slug": slug,
                "description": f"{store} ships from {city} with tracked delivery across India.",
                "legal_name": f"{store.replace('&', 'and')} Private Limited",
                "tax_identifier": f"{29 + len(sellers):02d}ABCDE{1234 + len(sellers)}F1Z{len(sellers)}",
                "support_email": f"support@{slug}.in",
                "kyc_status": SellerProfile.KycStatus.APPROVED,
                "submitted_at": self.now - timedelta(days=120),
                "reviewed_at": self.now - timedelta(days=118),
            }
            if profile:
                for field, value in profile_fields.items():
                    setattr(profile, field, value)
                profile.save()
            else:
                SellerProfile.objects.create(user=user, **profile_fields)
            warehouse = Warehouse.objects.filter(seller=user, is_default=True).first()
            if warehouse is None:
                warehouse = Warehouse.objects.create(
                    seller=user,
                    name=f"{city} fulfilment centre",
                    code=f"{slug}-main",
                    address_line_1="Plot 18, Industrial Area Phase II",
                    city=city,
                    state=state,
                    postal_code=pin,
                    country_code="IN",
                    is_default=True,
                )
            sellers[user.id] = {
                "user": user,
                "warehouse": warehouse,
                "categories": categories,
            }
        return sellers

    def _seller_for_category(self, slug):
        for seller in self.sellers.values():
            if slug in seller["categories"]:
                return seller
        raise CommandError(f"No demo seller covers category {slug}.")

    def _spec_attribute(self, name):
        existing = Attribute.objects.filter(name__iexact=name).first()
        if existing:
            return existing
        attribute, _ = Attribute.objects.get_or_create(
            code=f"spec-{name.lower().replace(' ', '-').replace('/', '-')}"[:80],
            defaults={"name": name, "data_type": Attribute.DataType.TEXT},
        )
        return attribute

    def _size_attribute(self):
        attribute, _ = Attribute.objects.get_or_create(
            code="size",
            defaults={"name": "Size", "data_type": Attribute.DataType.SIZE},
        )
        values = {}
        for order, label in enumerate(
            APPAREL_SIZES + SHOE_SIZES + ["30", "32", "34", "36"]
        ):
            values[label], _ = AttributeValue.objects.get_or_create(
                attribute=attribute,
                value=label.lower().replace(" ", "-"),
                defaults={"label": label, "sort_order": order},
            )
        for slug in ("fashion", "sports"):
            category = Category.objects.get(slug=slug, parent__isnull=True)
            CategoryAttribute.objects.update_or_create(
                category=category,
                attribute=attribute,
                defaults={"is_variant": True, "is_filterable": True, "sort_order": 0},
            )
        return values

    def seed_catalogue(self):
        size_values = self._size_attribute()
        for product in Product.objects.select_related("category").prefetch_related(
            "variants"
        ):
            key = product.slug.split("-", 1)[1] if "-" in product.slug else product.slug
            content = PRODUCTS.get(key)
            if content is None:
                continue
            brand, weight, short, description, specs = content
            seller = self._seller_for_category(product.category.slug)
            product.brand = self.brands[brand]
            product.short_description = short
            product.description = description
            product.search_keywords = (
                f"{self.brands[brand].name} {product.category.name}".lower()
            )
            product.maximum_quantity = Decimal("5.000")
            if product.seller_id != seller["user"].id:
                product.seller = seller["user"]
                Inventory.objects.filter(variant__product=product).update(
                    warehouse=seller["warehouse"]
                )
            product.save()

            for spec_order, (name, value) in enumerate(specs.items()):
                attribute = self._spec_attribute(name)
                CategoryAttribute.objects.get_or_create(
                    category=product.category,
                    attribute=attribute,
                    defaults={
                        "show_in_specifications": True,
                        "sort_order": 10 + spec_order,
                    },
                )
                ProductAttributeValue.objects.update_or_create(
                    product=product, attribute=attribute, defaults={"value": value}
                )

            default_variant = product.variants.order_by(
                "-is_default", "created_at"
            ).first()
            default_variant.weight = Decimal(weight)
            default_variant.save(update_fields=("weight", "updated_at"))
            self._stock(default_variant, seller["warehouse"], key)

            sizes = SIZED_PRODUCTS.get(key)
            if sizes and not default_variant.attribute_assignments.exists():
                middle = sizes[len(sizes) // 2 - (1 if len(sizes) % 2 == 0 else 0)]
                update_variant(
                    variant=default_variant,
                    attribute_values=[size_values[middle]],
                    variant_data={"title": middle},
                )
                for size in sizes:
                    if size == middle:
                        continue
                    variant = create_variant(
                        product=product,
                        attribute_values=[size_values[size]],
                        variant_data={
                            "title": size,
                            "sku": f"{default_variant.sku}-{size.replace(' ', '')}",
                            "mrp": default_variant.mrp,
                            "selling_price": default_variant.selling_price,
                            "weight": default_variant.weight,
                            "is_default": False,
                        },
                    )
                    self._stock(variant, seller["warehouse"], key)

    def _stock(self, variant, warehouse, key):
        inventory = Inventory.objects.filter(variant=variant).first()
        # A handful of deliberately low / sold-out items make stock badges real.
        if key in {"snap-instant-camera", "signature-eau-de-parfum"}:
            quantity = Decimal("3.000")
        elif key == "arch-wall-mirror":
            quantity = Decimal("0.000")
        else:
            quantity = Decimal(self.rng.randint(25, 140))
        if inventory is None:
            Inventory.objects.create(
                warehouse=warehouse,
                variant=variant,
                on_hand_quantity=quantity,
                low_stock_threshold=Decimal("5.000"),
            )
        elif inventory.reserved_quantity == 0:
            inventory.on_hand_quantity = quantity
            inventory.save(update_fields=("on_hand_quantity", "updated_at"))

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------
    def seed_shipping_and_coupons(self):
        provider, _ = ShippingProvider.objects.update_or_create(
            code="swiftship",
            defaults={
                "name": "SwiftShip Express",
                "adapter_code": "manual",
                "configuration": {
                    "base_rate": "49.00",
                    "per_kg_rate": "18.00",
                    "estimated_days": 4,
                    "currency": "INR",
                },
                "priority": 10,
                "is_global_default": True,
                "supports_cod": True,
                "supports_reverse_pickup": True,
                "maximum_weight": Decimal("60.000"),
                "health_status": ShippingProvider.Health.HEALTHY,
            },
        )
        ShippingServiceArea.objects.update_or_create(
            provider=provider,
            country_code="IN",
            state="",
            city="",
            postal_code="",
            defaults={
                "supports_cod": True,
                "supports_reverse_pickup": True,
                "maximum_weight": Decimal("60.000"),
            },
        )
        coupons = [
            (
                "WELCOME10",
                "10% off your first order",
                DiscountType.PERCENTAGE,
                "10.00",
                "499.00",
                "300.00",
            ),
            (
                "FESTIVE500",
                "₹500 off festive orders above ₹4,999",
                DiscountType.FIXED,
                "500.00",
                "4999.00",
                None,
            ),
            (
                "FREESHIP",
                "₹99 off shipping on orders above ₹999",
                DiscountType.FIXED,
                "99.00",
                "999.00",
                None,
            ),
        ]
        for code, name, kind, value, minimum, cap in coupons:
            Coupon.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "discount_type": kind,
                    "value": value,
                    "minimum_order_amount": minimum,
                    "maximum_discount": cap,
                    "per_user_limit": 1 if code == "WELCOME10" else None,
                    "ends_at": self.now + timedelta(days=90),
                },
            )

    def seed_homepage(self):
        sections = [
            (
                "demo-categories",
                "category_grid",
                "Shop by category",
                "",
                "grid",
                {},
                6,
                15,
            ),
            (
                "demo-new-arrivals",
                "new_arrivals",
                "New this week",
                "",
                "carousel",
                {"ordering": "-created_at"},
                10,
                30,
            ),
            (
                "demo-electronics",
                "product_carousel",
                "Desk & audio upgrades",
                "Electronics",
                "carousel",
                {"category_slug": "electronics"},
                10,
                40,
            ),
            ("demo-brands", "top_brands", "Brands people love", "", "grid", {}, 8, 50),
            (
                "demo-home",
                "product_grid",
                "Make home feel calmer",
                "Home",
                "grid",
                {"category_slug": "home"},
                10,
                60,
            ),
            (
                "demo-fitness",
                "best_sellers",
                "Fitness best sellers",
                "Sports",
                "carousel",
                {"category_slug": "sports"},
                10,
                70,
            ),
        ]
        for key, kind, title, subtitle, layout, source, limit, order in sections:
            existing = HomepageSection.objects.filter(
                configuration__seed_key=key
            ).first()
            values = {
                "section_type": kind,
                "title": title,
                "subtitle": subtitle,
                "layout": layout,
                "content_source": source,
                "configuration": {"seed_key": key},
                "item_limit": limit,
                "sort_order": order,
                "is_active": True,
            }
            if existing:
                for field, value in values.items():
                    setattr(existing, field, value)
                existing.save()
            else:
                HomepageSection.objects.create(**values)

    def seed_customers(self):
        customer_group = Group.objects.get(name="customer")
        customers = []
        for index, (first, last, city, state, pin, street) in enumerate(CUSTOMERS):
            email = (
                "customer@animorax.local"
                if index == 1
                else f"{first}.{last}@{DEMO_DOMAIN}".lower()
            )
            user, created = self.User.objects.get_or_create(
                email=email,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "mobile_number": f"+9198{index:02d}{self.rng.randint(100000, 999999)}",
                    "is_active": True,
                },
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
                self.User.objects.filter(pk=user.pk).update(
                    date_joined=self.now - timedelta(days=self.rng.randint(95, 400))
                )
            user.groups.add(customer_group)
            if not Address.objects.filter(user=user).exists():
                Address.objects.create(
                    user=user,
                    label="Home",
                    recipient_name=f"{first} {last}",
                    mobile_number=user.mobile_number or "+919800000000",
                    address_line_1=street,
                    city=city,
                    state=state,
                    postal_code=pin,
                    country_code="IN",
                    is_default=True,
                )
                if index % 4 == 0:
                    Address.objects.create(
                        user=user,
                        label="Work",
                        recipient_name=f"{first} {last}",
                        mobile_number=user.mobile_number or "+919800000000",
                        address_line_1="Level 6, Tech Park Tower B",
                        city=city,
                        state=state,
                        postal_code=pin,
                        country_code="IN",
                        is_default=False,
                    )
            customers.append(user)
        return customers

    # ------------------------------------------------------------------
    # Orders (through the real API and services)
    # ------------------------------------------------------------------
    def seed_orders(self, count, start=0):
        variants = list(
            ProductVariant.objects.filter(
                is_active=True,
                product__status=Product.Status.APPROVED,
                inventory_balances__on_hand_quantity__gte=10,
            )
            .select_related("product")
            .distinct()
        )
        if not variants:
            raise CommandError("No in-stock variants available for demo orders.")
        # Popular products get picked more often so best sellers emerge.
        weights = [3 if i % 5 == 0 else 1 for i in range(len(variants))]
        # Lifecycle mix: mostly delivered history, some in flight, some cancelled.
        plan = (
            ["delivered"] * 34
            + ["out_for_delivery"] * 3
            + ["in_transit"] * 5
            + ["ready_for_pickup"] * 4
            + ["packed"] * 3
            + ["confirmed"] * 6
            + ["cancelled"] * 5
        )
        self.rng.shuffle(plan)
        plan = (plan * (count // len(plan) + 1))[:count]

        self.created_orders = []
        for index, target in enumerate(plan):
            if index < start:
                continue
            customer = self.customers[index % len(self.customers)]
            picks = self.rng.choices(
                variants, weights=weights, k=self.rng.choice((1, 1, 2, 2, 3))
            )
            unique = {variant.id: variant for variant in picks}.values()
            order = self._place_order(customer, list(unique), index)
            if order is None:
                continue
            # Older orders are delivered; in-flight orders are recent.
            if target == "delivered":
                placed_at = self.now - timedelta(
                    days=self.rng.randint(8, 88), hours=self.rng.randint(0, 23)
                )
            elif target == "cancelled":
                placed_at = self.now - timedelta(
                    days=self.rng.randint(2, 60), hours=self.rng.randint(0, 23)
                )
            else:
                placed_at = self.now - timedelta(
                    days=self.rng.randint(0, 4), hours=self.rng.randint(1, 20)
                )
            self._advance(order, target, customer, placed_at)
            self.created_orders.append((order, target, placed_at))
            self.stdout.write(
                f"  order {index + 1:>3}/{count} {order.order_number} -> {target}"
            )

        self.seed_reviews_and_returns()

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def _place_order(self, customer, variants, index):
        cart = Cart.objects.filter(user=customer, status=Cart.Status.ACTIVE).first()
        if cart is None:
            cart = Cart.objects.create(user=customer)
        cart.items.all().delete()
        for variant in variants:
            CartItem.objects.create(
                cart=cart,
                variant=variant,
                quantity=Decimal(self.rng.choice((1, 1, 1, 2))),
            )
        address = Address.objects.filter(user=customer).order_by("-is_default").first()
        client = self._client(customer)
        quote = client.post(
            "/api/v1/checkout/quotes/",
            {"address": str(address.id), "payment_method": "cod"},
            format="json",
        )
        if quote.status_code != 201 and quote.status_code != 200:
            self.stderr.write(f"  quote failed for {customer.email}: {quote.json()}")
            return None
        key = f"demo-order-{customer.id}-{index}"
        response = client.post(
            "/api/v1/orders/",
            {"checkout_quote": quote.json()["data"]["id"], "idempotency_key": key},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        if response.status_code not in (200, 201):
            self.stderr.write(f"  order failed for {customer.email}: {response.json()}")
            return None
        return Order.objects.get(pk=response.json()["data"]["id"])

    def _advance(self, order, target, customer, placed_at):
        if target == "cancelled":
            self._client(customer).post(
                f"/api/v1/orders/{order.id}/cancel/",
                {
                    "reason": self.rng.choice(
                        [
                            "Ordered by mistake",
                            "Found a better price",
                            "Delivery date too late",
                        ]
                    )
                },
                format="json",
            )
            self._retime(order, placed_at, cancelled=True)
            return
        if target == "confirmed":
            self._retime(order, placed_at)
            return

        steps = ["picked_up", "in_transit", "out_for_delivery", "delivered"]
        stop = {
            "packed": 0,
            "ready_for_pickup": 0,
            "in_transit": 2,
            "out_for_delivery": 3,
            "delivered": 4,
        }[target]
        for seller_order in order.seller_orders.select_related("seller"):
            pack_seller_order(seller_order=seller_order, actor=seller_order.seller)
            if target == "packed":
                continue
            create_shipment(
                seller=seller_order.seller,
                seller_order_id=seller_order.id,
                idempotency_key=f"demo-shipment-{seller_order.id}",
            )
            shipment = (
                Shipment.objects.filter(seller_order=seller_order)
                .order_by("-created_at")
                .first()
            )
            if shipment is None:
                continue
            for step_index, status in enumerate(steps[:stop]):
                apply_tracking_event(
                    shipment_id=shipment.id,
                    status=status,
                    occurred_at=timezone.now(),
                    provider_event_id=f"demo-{shipment.id}-{status}",
                    location=[
                        seller_order.seller.first_name + "'s hub",
                        "Regional sort centre",
                        "Local delivery hub",
                        "Customer doorstep",
                    ][step_index],
                    description={
                        "picked_up": "Shipment picked up from seller",
                        "in_transit": "In transit to destination city",
                        "out_for_delivery": "Out for delivery with courier partner",
                        "delivered": "Delivered and signed for",
                    }[status],
                )
        self._retime(order, placed_at)

    @staticmethod
    def _step_time(placed_at, status):
        offsets = {
            "confirmed": timedelta(minutes=2),
            "processing": timedelta(hours=2),
            "packed": timedelta(hours=9),
            "ready_for_pickup": timedelta(hours=14),
            "picked_up": timedelta(hours=20),
            "shipped": timedelta(hours=20),
            "in_transit": timedelta(days=1, hours=8),
            "out_for_delivery": timedelta(days=3, hours=2),
            "delivered": timedelta(days=3, hours=7),
            "cancelled": timedelta(hours=3),
        }
        return placed_at + offsets.get(status, timedelta(minutes=1))

    def _retime(self, order, placed_at, cancelled=False):
        """Rewrite auto timestamps so the order history looks naturally aged."""
        history = list(
            OrderStatusHistory.objects.filter(order=order).order_by("created_at")
        )
        for event in history:
            moment = self._step_time(placed_at, event.status)
            if event.status in {"pending", "payment_pending"}:
                moment = placed_at
            OrderStatusHistory.objects.filter(pk=event.pk).update(created_at=moment)
        last = max(
            [self._step_time(placed_at, e.status) for e in history] or [placed_at]
        )
        Order.objects.filter(pk=order.pk).update(placed_at=placed_at, updated_at=last)
        SellerOrder.objects.filter(order=order).update(
            created_at=placed_at, updated_at=last
        )
        OrderItem.objects.filter(seller_order__order=order).update(created_at=placed_at)
        for shipment in Shipment.objects.filter(seller_order__order=order):
            updates = {
                "created_at": self._step_time(placed_at, "ready_for_pickup"),
                "updated_at": last,
            }
            if shipment.delivered_at:
                updates["delivered_at"] = self._step_time(placed_at, "delivered")
            updates["estimated_delivery_at"] = placed_at + timedelta(days=4)
            Shipment.objects.filter(pk=shipment.pk).update(**updates)
        for event in ShipmentTrackingEvent.objects.filter(
            shipment__seller_order__order=order
        ):
            moment = self._step_time(placed_at, event.status)
            ShipmentTrackingEvent.objects.filter(pk=event.pk).update(
                occurred_at=moment, created_at=moment
            )
        Shipment.objects.filter(seller_order__order=order).exclude(
            last_tracking_event_at__isnull=True
        ).update(last_tracking_event_at=last, last_tracking_sync_at=last)

    def seed_reviews_and_returns(self):
        delivered = [
            (o, at) for o, target, at in self.created_orders if target == "delivered"
        ]
        self.rng.shuffle(delivered)
        returns_made = 0
        for order, placed_at in delivered:
            order.refresh_from_db()
            if order.status != OrderStatus.DELIVERED:
                continue
            client = self._client(order.user)
            delivered_at = self._step_time(placed_at, "delivered")
            for item in OrderItem.objects.filter(seller_order__order=order):
                if self.rng.random() > 0.72:
                    continue
                rating = self.rng.choices((5, 4, 3, 2), weights=(55, 30, 11, 4))[0]
                used = set(
                    ProductReview.objects.filter(
                        product_id=item.product_id
                    ).values_list("title", flat=True)
                )
                options = [t for t in REVIEW_TEMPLATES[rating] if t[0] not in used]
                if not options:
                    continue
                title, body = self.rng.choice(options)
                response = client.post(
                    "/api/v1/engagement/mine/product-reviews/",
                    {
                        "order_item": str(item.id),
                        "rating": rating,
                        "title": title,
                        "body": body,
                    },
                    format="json",
                )
                if response.status_code in (200, 201):
                    ProductReview.objects.filter(
                        pk=response.json()["data"]["id"]
                    ).update(
                        status=ModerationStatus.APPROVED,
                        moderated_at=delivered_at + timedelta(days=3),
                        created_at=delivered_at
                        + timedelta(days=self.rng.randint(1, 6)),
                    )
            for seller_order in order.seller_orders.all():
                if self.rng.random() > 0.45:
                    continue
                response = client.post(
                    "/api/v1/engagement/mine/seller-reviews/",
                    {
                        "seller_order": str(seller_order.id),
                        "rating": self.rng.choice((5, 5, 4, 4, 3)),
                        "body": self.rng.choice(SELLER_REVIEW_BODIES),
                    },
                    format="json",
                )
                if response.status_code in (200, 201):
                    SellerReview.objects.filter(
                        pk=response.json()["data"]["id"]
                    ).update(
                        status=ModerationStatus.APPROVED,
                        created_at=delivered_at
                        + timedelta(days=self.rng.randint(1, 5)),
                    )

            # A couple of recent deliveries become return requests.
            if returns_made < 3 and placed_at > self.now - timedelta(days=25):
                for seller_order in order.seller_orders.all():
                    item = seller_order.items.first()
                    response = client.post(
                        "/api/v1/returns/",
                        {
                            "seller_order": str(seller_order.id),
                            "resolution": "refund"
                            if returns_made % 2 == 0
                            else "replacement",
                            "reason": [
                                "Size does not fit",
                                "Received a damaged item",
                                "Not as described",
                            ][returns_made],
                            "customer_note": "Packaging was intact; product itself has the issue.",
                            "idempotency_key": f"demo-return-{seller_order.id}",
                            "items": [
                                {"order_item": str(item.id), "quantity": "1.000"}
                            ],
                        },
                        format="json",
                    )
                    if response.status_code in (200, 201):
                        requested = delivered_at + timedelta(days=2)
                        ReturnRequest.objects.filter(
                            pk=response.json()["data"]["id"]
                        ).update(requested_at=requested)
                        ReturnStatusHistory.objects.filter(
                            return_request_id=response.json()["data"]["id"]
                        ).update(created_at=requested)
                        returns_made += 1
                        break

    # ------------------------------------------------------------------
    # Engagement
    # ------------------------------------------------------------------
    def seed_wishlists(self):
        order_template, _ = NotificationTemplate.objects.get_or_create(
            code="order-status-update",
            channel="in_app",
            defaults={
                "subject_template": "Order {{ order_number }} {{ status }}",
                "body_template": "Your order is now {{ status }}. Track it any time from Orders.",
            },
        )
        promo_template, _ = NotificationTemplate.objects.get_or_create(
            code="promotion",
            channel="in_app",
            defaults={
                "subject_template": "{{ headline }}",
                "body_template": "{{ body }}",
            },
        )
        products = list(Product.objects.filter(status=Product.Status.APPROVED))
        for customer in self.customers:
            wishlist, _ = Wishlist.objects.get_or_create(user=customer)
            for product in self.rng.sample(products, k=self.rng.randint(2, 6)):
                WishlistItem.objects.get_or_create(wishlist=wishlist, product=product)
            orders = Order.objects.filter(user=customer).order_by("-placed_at")[:3]
            for order in orders:
                status_label = OrderStatus(order.status).label.lower()
                Notification.objects.get_or_create(
                    user=customer,
                    channel="in_app",
                    subject=f"Order {order.order_number} {status_label}",
                    defaults={
                        "template": order_template,
                        "context": {
                            "order_number": order.order_number,
                            "status": status_label,
                        },
                        "body": f"Your order is now {status_label}. Track it any time from Orders.",
                        "status": Notification.Status.SENT,
                        "sent_at": order.updated_at,
                        "read_at": order.updated_at
                        if self.rng.random() < 0.5
                        else None,
                    },
                )
            Notification.objects.get_or_create(
                user=customer,
                channel="in_app",
                subject="Festive sale: ₹500 off with FESTIVE500",
                defaults={
                    "template": promo_template,
                    "body": "Save ₹500 on orders above ₹4,999 this week. Coupon applied at checkout.",
                    "status": Notification.Status.SENT,
                    "sent_at": self.now - timedelta(days=1),
                },
            )

    def seed_support(self):
        for index, (subject, message) in enumerate(SUPPORT_TICKETS):
            customer = self.customers[index * 3]
            order = Order.objects.filter(user=customer).order_by("-placed_at").first()
            response = self._client(customer).post(
                "/api/v1/engagement/support/tickets/",
                {
                    "subject": subject,
                    "order": str(order.id) if order else None,
                    "message": message,
                },
                format="json",
            )
            if response.status_code in (200, 201) and index % 2 == 1:
                ticket_id = response.json()["data"]["id"]
                SupportTicket.objects.filter(pk=ticket_id).update(
                    status=SupportTicket.Status.RESOLVED,
                    resolved_at=self.now - timedelta(hours=6),
                )
                SupportMessage.objects.filter(ticket_id=ticket_id).update(
                    created_at=self.now - timedelta(days=1)
                )

    # ------------------------------------------------------------------
    def summary(self):
        demo = f"@{DEMO_DOMAIN}"
        rows = [
            (
                "Sellers (approved)",
                SellerProfile.objects.filter(kyc_status="approved").count(),
            ),
            ("Customers", len(self.customers)),
            ("Brands", Brand.objects.count()),
            (
                "Products / variants",
                f"{Product.objects.count()} / {ProductVariant.objects.count()}",
            ),
            ("Orders", Order.objects.count()),
            ("Shipments", Shipment.objects.count()),
            ("Product reviews", ProductReview.objects.count()),
            ("Return requests", ReturnRequest.objects.count()),
            ("Support tickets", SupportTicket.objects.count()),
        ]
        self.stdout.write(self.style.SUCCESS("\nDemo data ready:"))
        for label, value in rows:
            self.stdout.write(f"  {label:<22} {value}")
        self.stdout.write(
            f"\nDemo password for every {demo} account and the seller "
            f"{LOCAL_VENDOR_EMAIL} (if newly created): {DEMO_PASSWORD}"
        )
