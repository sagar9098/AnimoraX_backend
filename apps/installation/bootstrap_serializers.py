from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models as db_models

from apps.accounts.models import User
from apps.common import api_serializers as serializers
from apps.marketplace.models import BusinessSettings, IntegrationSettings
from apps.marketplace.serializers import BusinessSettingsSerializer
from apps.storefront.currency import STORE_CURRENCIES
from apps.storefront.locales import SUPPORTED_LOCALES
from apps.themes.builtins import BUILTIN_THEMES

BUSINESS_FIELDS = tuple(
    field.name
    for field in BusinessSettings._meta.fields
    if isinstance(
        field,
        (
            db_models.BooleanField,
            db_models.DecimalField,
            db_models.PositiveIntegerField,
            db_models.PositiveSmallIntegerField,
        ),
    )
    and not field.primary_key
)
INTEGRATION_FLAGS = tuple(
    field.name
    for field in IntegrationSettings._meta.fields
    if isinstance(field, db_models.BooleanField)
)
COUNTRIES = frozenset(
    (
        "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD "
        "BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA "
        "CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE "
        "DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA "
        "GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK "
        "HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP "
        "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT "
        "LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS "
        "MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ "
        "OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS "
        "RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST "
        "SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW "
        "TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA "
        "ZM ZW"
    ).split()
)


class InitialBusinessSerializer(BusinessSettingsSerializer):
    class Meta:
        model = BusinessSettings
        fields = BUSINESS_FIELDS


class AdministratorSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150, allow_blank=True, default="")
    email = serializers.EmailField(max_length=254)
    mobile_number = serializers.RegexField(
        r"^\+[1-9]\d{7,14}$", max_length=20, required=False, allow_blank=True
    )
    password = serializers.CharField(
        min_length=12, max_length=128, trim_whitespace=False, write_only=True
    )
    password_confirm = serializers.CharField(
        max_length=128, trim_whitespace=False, write_only=True
    )

    def validate(self, values):
        if values["password"] != values["password_confirm"]:
            raise serializers.ValidationError(
                {"password_confirm": "Passwords do not match."}
            )
        user = User(
            email=values["email"],
            first_name=values["first_name"],
            last_name=values["last_name"],
        )
        try:
            validate_password(values["password"], user)
        except DjangoValidationError as error:
            raise serializers.ValidationError({"password": error.messages}) from error
        return values


class StoreSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=2, max_length=100)
    legal_name = serializers.CharField(min_length=2, max_length=180)
    email = serializers.EmailField()
    phone = serializers.RegexField(r"^\+[1-9]\d{7,14}$", max_length=20)
    address_line_1 = serializers.CharField(min_length=3, max_length=255)
    city = serializers.CharField(max_length=120)
    state = serializers.CharField(max_length=120)
    postal_code = serializers.CharField(max_length=20)
    country_code = serializers.ChoiceField(choices=sorted(COUNTRIES))
    tax_identifier = serializers.CharField(max_length=64, allow_blank=True, default="")
    default_tax_rate = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=0, max_value=100
    )
    tax_mode = serializers.ChoiceField(
        choices=("category", "product", "order"), default="category"
    )
    currency = serializers.ChoiceField(choices=STORE_CURRENCIES)
    locales = serializers.ListField(
        child=serializers.ChoiceField(choices=SUPPORTED_LOCALES),
        min_length=1,
        max_length=len(SUPPORTED_LOCALES),
    )
    business_model = serializers.ChoiceField(choices=("multi", "single"))
    footer_tax_notice = serializers.CharField(
        max_length=300, allow_blank=True, default=""
    )
    shipping_mode = serializers.ChoiceField(
        choices=("flat", "free", "later"), default="later"
    )
    shipping_charge = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0, default=0
    )


class SetupSerializer(serializers.Serializer):
    administrator = AdministratorSerializer()
    store = StoreSerializer()
    business = InitialBusinessSerializer()
    theme = serializers.ChoiceField(
        choices=tuple(theme["slug"] for theme in BUILTIN_THEMES)
    )
    requested_integrations = serializers.ListField(
        child=serializers.ChoiceField(choices=INTEGRATION_FLAGS),
        default=list,
        max_length=len(INTEGRATION_FLAGS),
    )
    payment_gateways = serializers.ListField(
        child=serializers.CharField(max_length=32), default=list, max_length=14
    )
    shipping_carriers = serializers.ListField(
        child=serializers.CharField(max_length=32), default=list, max_length=14
    )
    storage_preference = serializers.ChoiceField(
        choices=("local", "s3", "cloudinary"), default="local"
    )
    confirm = serializers.BooleanField()

    def validate(self, values):
        from apps.payments.models import PaymentProvider
        from apps.shipping.providers.registry import registry

        if not values["confirm"]:
            raise serializers.ValidationError(
                {
                    ("confirm"): (
                        "Confirm the reviewed setup before creating the administrator."
                    )
                }
            )
        online = {value for value, _ in PaymentProvider.Adapter.choices} - {
            "manual",
            "wallet",
            "internal_cash",
        }
        if set(values["payment_gateways"]) - online:
            raise serializers.ValidationError(
                {"payment_gateways": "Choose supported payment gateways."}
            )
        carriers = set(registry._adapters)
        if set(values["shipping_carriers"]) - carriers:
            raise serializers.ValidationError(
                {"shipping_carriers": "Choose supported shipping carriers."}
            )
        business = values["business"]
        for name in BUSINESS_FIELDS:
            business.setdefault(
                name,
                False
                if name == "online_payment_enabled"
                else BusinessSettings._meta.get_field(name).get_default(),
            )
        if not any(
            business.get(name, BusinessSettings._meta.get_field(name).get_default())
            for name in (
                "cod_enabled",
                "online_payment_enabled",
                "offline_payment_enabled",
                "wallet_enabled",
            )
        ):
            raise serializers.ValidationError(
                {"business": "Enable at least one checkout payment method."}
            )
        if business.get("online_payment_enabled") and not values["payment_gateways"]:
            raise serializers.ValidationError(
                {
                    ("payment_gateways"): (
                        "Choose a gateway to configure for online payments."
                    )
                }
            )
        if business.get("loyalty_enabled") and not business.get("wallet_enabled"):
            raise serializers.ValidationError(
                {"business": "Enable the wallet when enabling loyalty redemption."}
            )
        if business.get("referral_enabled") and not business.get("wallet_enabled"):
            raise serializers.ValidationError(
                {"business": "Enable the wallet when enabling referral rewards."}
            )
        return values
