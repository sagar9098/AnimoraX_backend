from apps.themes.models import ThemeAssignment
from apps.themes.serializers import ThemeResolveQuerySerializer
from apps.themes.services import _candidate_scopes


def test_mobile_app_scopes_are_independent():
    for scope in (ThemeAssignment.Scope.CUSTOMER_APP, ThemeAssignment.Scope.SELLER_APP):
        query = ThemeResolveQuerySerializer(data={"application": scope})
        assert query.is_valid(), query.errors
        assert _candidate_scopes(
            application=scope, seller_id="", campaign_id="", page_id=""
        ) == [(scope, ""), (ThemeAssignment.Scope.GLOBAL, "")]


def test_mobile_scope_does_not_change_website_default():
    query = ThemeResolveQuerySerializer(data={})
    assert query.is_valid()
    assert query.validated_data["application"] == "customer_website"
