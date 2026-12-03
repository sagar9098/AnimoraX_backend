from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.browser_refresh import rotate_browser_session
from apps.accounts.models import BrowserRefreshRotation, User
from apps.accounts.services.registration import create_token_pair

pytestmark = pytest.mark.django_db(transaction=True)
BINDING = "browser-bound-secret-value-1234567890"


def test_parallel_browser_requests_receive_one_rotation():
    user = User.objects.create_user(
        email="rotation@example.test", password="Rotate-test-123!"
    )
    original = create_token_pair(user)

    def exchange(_):
        close_old_connections()
        try:
            return rotate_browser_session(original["refresh"], BINDING)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(exchange, range(8)))
    assert len({result["refresh"] for result in results}) == 1
    assert len({result["access"] for result in results}) == 1
    assert BrowserRefreshRotation.objects.count() == 1
    with pytest.raises(AuthenticationFailed):
        rotate_browser_session(original["refresh"], "another-browser-secret-1234567890")
    RefreshToken(results[0]["refresh"]).blacklist()
    with pytest.raises(AuthenticationFailed):
        rotate_browser_session(original["refresh"], BINDING)


def test_replay_expires_and_password_change_revokes_cached_rotation():
    user = User.objects.create_user(
        email="rotation-revoke@example.test", password="Rotate-test-123!"
    )
    original = create_token_pair(user)
    rotate_browser_session(original["refresh"], BINDING)
    user.set_password("Changed-test-123!")
    user.save()
    with pytest.raises(AuthenticationFailed):
        rotate_browser_session(original["refresh"], BINDING)
    fresh = create_token_pair(user)
    rotate_browser_session(fresh["refresh"], BINDING)
    BrowserRefreshRotation.objects.update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(AuthenticationFailed):
        rotate_browser_session(fresh["refresh"], BINDING)
