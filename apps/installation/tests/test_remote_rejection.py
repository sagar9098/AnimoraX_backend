from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.installation import client, services


class RemoteRejectionTests(SimpleTestCase):
    def test_release_notice_without_link_disables_direct_download(self):
        licence = self.licence()
        services._record_release(
            licence,
            {
                "update_available": True,
                "version": "1.1.1",
                "release_notes": "Update from marketplace",
                "download_url": None,
            },
        )
        self.assertEqual(licence.latest_version, "1.1.1")
        self.assertFalse(licence.update_download_available)
        services._record_release(
            licence,
            {
                "update_available": True,
                "version": "1.1.2",
                "download_url": "https://example.com/update",
            },
        )
        self.assertTrue(licence.update_download_available)

    def test_client_distinguishes_licence_rejection_from_proxy_error(self):
        from io import BytesIO
        from urllib.error import HTTPError

        for status, body, expected in (
            (
                400,
                b'{"error":{"details":{"license":["Token no longer active"]}}}',
                client.LicenceServerRejected,
            ),
            (404, b"<html>Route unavailable</html>", client.LicenceServerError),
        ):
            error = HTTPError(
                "https://licence.example.com/validate/",
                status,
                "Error",
                {},
                BytesIO(body),
            )
            with (
                self.subTest(status=status),
                patch.object(
                    client, "_base_url", return_value="https://licence.example.com"
                ),
                patch.object(client, "urlopen", side_effect=error),
            ):
                with self.assertRaises(expected) as caught:
                    client.call("validate", {})
                self.assertIs(type(caught.exception), expected)

    def licence(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        return SimpleNamespace(
            token="previous-token",
            domain="shop.example.com",
            installation_id="installation",
            last_checked_at=timezone.now(),
            last_error="",
            save=Mock(),
        )

    def test_definitive_rejection_clears_old_token(self):
        licence = self.licence()
        with (
            patch.object(
                client,
                "call",
                side_effect=client.LicenceServerRejected(
                    "This installation was replaced."
                ),
            ),
            patch.object(services, "clear_licence_state_cache"),
        ):
            services.refresh(force=True, licence=licence)
        self.assertEqual(licence.token, "")
        self.assertIn("replaced", licence.last_error)
        licence.save.assert_called_once()

    def test_outage_retains_signed_token_for_existing_grace(self):
        licence = self.licence()
        with (
            patch.object(
                client,
                "call",
                side_effect=client.LicenceServerUnavailable("Temporarily unavailable."),
            ),
            patch.object(services, "clear_licence_state_cache"),
        ):
            services.refresh(force=True, licence=licence)
        self.assertEqual(licence.token, "previous-token")
        licence.save.assert_called_once()

    @override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    )
    def test_active_traffic_checks_replacement_after_five_minutes(self):
        from datetime import timedelta

        from django.core.cache import cache

        from apps.installation.enforcement import is_licensed

        cache.clear()
        state = {
            "status": services.STATUS_ACTIVE,
            "is_activated": True,
            "last_checked_at": timezone.now() - timedelta(minutes=6),
        }
        with (
            patch.object(
                services, "licence_status", side_effect=[state, {"is_activated": False}]
            ),
            patch.object(services, "refresh") as refresh,
        ):
            self.assertFalse(is_licensed())
            refresh.assert_called_once_with(force=True)
        cache.clear()

    @override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    )
    def test_recent_validation_does_not_request_author_server_again(self):
        from django.core.cache import cache

        from apps.installation.enforcement import is_licensed

        cache.clear()
        state = {
            "status": services.STATUS_ACTIVE,
            "is_activated": True,
            "last_checked_at": timezone.now(),
        }
        with (
            patch.object(services, "licence_status", return_value=state),
            patch.object(services, "refresh") as refresh,
        ):
            self.assertTrue(is_licensed())
            self.assertTrue(is_licensed())
            refresh.assert_not_called()
        cache.clear()
