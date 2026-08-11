import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from rest_framework.test import APIRequestFactory

from apps.accounts.permissions import IsSellerOrAdmin
from apps.accounts.roles import SELLER_ROLE

pytestmark = pytest.mark.django_db


def request_for(user):
    request = APIRequestFactory().get("/")
    request.user = user
    return request


def test_seller_role_permission_accepts_seller():
    seller = get_user_model().objects.create_user(
        email="seller@example.com",
        password="Strong-test-password-123",
    )
    seller.groups.add(Group.objects.get(name=SELLER_ROLE))

    assert IsSellerOrAdmin().has_permission(request_for(seller), None)


def test_seller_role_permission_rejects_anonymous_user():
    assert not IsSellerOrAdmin().has_permission(
        request_for(AnonymousUser()),
        None,
    )
