"""Supabase SDK HTTP contract tests using only an in-memory transport."""

from __future__ import annotations

import json
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
from supabase import create_client
from supabase.lib.client_options import SyncClientOptions

from src.supabase_auth import (
    AuthServiceError,
    login_user,
    register_user,
    request_password_recovery,
)


SUPABASE_URL = "https://supabase.contract.test"
PUBLISHABLE_KEY = "publishable-test-key"
USER_ID = "00000000-0000-4000-8000-000000000001"
USER_EMAIL = "an@example.com"
PROFILE_NAME = "Nguyễn An"


class SupabaseHttpContractTests(TestCase):
    """Exercise the installed Supabase SDK without making network requests."""

    def setUp(self) -> None:
        self.requests: list[dict[str, object]] = []
        self.login_status = 200
        self.recovery_status = 200
        self.transport = httpx.MockTransport(self._handle_request)
        self.config_patch = patch(
            "src.supabase_auth.get_supabase_config",
            return_value=(SUPABASE_URL, PUBLISHABLE_KEY),
        )
        self.factory_patch = patch(
            "src.supabase_auth._CLIENT_FACTORY", side_effect=self._make_client
        )
        self.config_patch.start()
        self.factory_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.addCleanup(self.factory_patch.stop)

    def _make_client(self, url: str, key: str):
        http_client = httpx.Client(transport=self.transport)
        self.addCleanup(http_client.close)
        options = SyncClientOptions(
            auto_refresh_token=False,
            persist_session=False,
            httpx_client=http_client,
        )
        return create_client(url, key, options=options)

    @staticmethod
    def _user_payload() -> dict[str, object]:
        return {
            "id": USER_ID,
            "email": USER_EMAIL,
            "app_metadata": {"provider": "email", "providers": ["email"]},
            "user_metadata": {"display_name": PROFILE_NAME},
            "aud": "authenticated",
            "created_at": "2026-01-01T00:00:00Z",
        }

    def _handle_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "query": dict(request.url.params),
                "body": body,
                "headers": request.headers,
            }
        )

        if request.url.path == "/auth/v1/signup":
            return httpx.Response(200, json=self._user_payload())
        if request.url.path == "/auth/v1/token":
            if self.login_status != 200:
                return httpx.Response(
                    self.login_status,
                    json={
                        "code": "invalid_credentials",
                        "message": "Invalid login credentials",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "test-access-token",
                    "token_type": "bearer",
                    "expires_in": 3600,
                    "refresh_token": "test-refresh-token",
                    "user": self._user_payload(),
                },
            )
        if request.url.path == "/rest/v1/profiles":
            return httpx.Response(200, json={"display_name": PROFILE_NAME})
        if request.url.path == "/auth/v1/recover":
            if self.recovery_status != 200:
                return httpx.Response(
                    self.recovery_status,
                    json={"message": "Test email provider failure"},
                )
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"message": "Unexpected test route"})

    def _request(self, method: str, path: str) -> dict[str, object]:
        matches = [
            request
            for request in self.requests
            if request["method"] == method and request["path"] == path
        ]
        self.assertEqual(len(matches), 1, f"Expected one {method} {path} request")
        return matches[0]

    def test_signup_posts_email_and_display_name_metadata(self) -> None:
        register_user(" Nguyễn An ", " AN@EXAMPLE.COM ", "DemoPass123", "DemoPass123")

        request = self._request("POST", "/auth/v1/signup")
        self.assertEqual(
            request["body"],
            {
                "email": USER_EMAIL,
                "password": "DemoPass123",
                "data": {"display_name": PROFILE_NAME},
                "gotrue_meta_security": {"captcha_token": None},
            },
        )
        self.assertEqual(request["headers"]["apikey"], PUBLISHABLE_KEY)
        self.assertEqual(request["headers"]["authorization"], f"Bearer {PUBLISHABLE_KEY}")

    def test_login_and_profile_read_use_expected_auth_and_postgrest_contract(self) -> None:
        user, tokens = login_user(" AN@EXAMPLE.COM ", "DemoPass123")

        token_request = self._request("POST", "/auth/v1/token")
        self.assertEqual(token_request["query"], {"grant_type": "password"})
        self.assertEqual(
            token_request["body"],
            {
                "email": USER_EMAIL,
                "password": "DemoPass123",
                "data": {},
                "gotrue_meta_security": {"captcha_token": None},
            },
        )
        self.assertEqual(token_request["headers"]["apikey"], PUBLISHABLE_KEY)

        profile_request = self._request("GET", "/rest/v1/profiles")
        self.assertEqual(
            profile_request["query"],
            {"select": "display_name", "id": f"eq.{USER_ID}"},
        )
        self.assertEqual(profile_request["headers"]["apikey"], PUBLISHABLE_KEY)
        self.assertEqual(
            profile_request["headers"]["authorization"], "Bearer test-access-token"
        )
        self.assertEqual(
            user, {"id": USER_ID, "name": PROFILE_NAME, "email": USER_EMAIL}
        )
        self.assertEqual(tokens["access_token"], "test-access-token")
        self.assertEqual(tokens["refresh_token"], "test-refresh-token")

    def test_password_recovery_posts_email_and_redirect_without_exposing_errors(self) -> None:
        with patch("src.supabase_auth._read_setting", return_value=None):
            self.assertTrue(request_password_recovery(" AN@EXAMPLE.COM "))

        request = self._request("POST", "/auth/v1/recover")
        self.assertEqual(
            request["query"], {"redirect_to": "http://localhost:8501/?auth=recovery"}
        )
        self.assertEqual(
            request["body"],
            {
                "email": USER_EMAIL,
                "gotrue_meta_security": {"captcha_token": None},
            },
        )

    def test_invalid_credentials_are_mapped_to_generic_login_error(self) -> None:
        self.login_status = 400

        with self.assertRaisesRegex(AuthServiceError, "^Email hoặc mật khẩu chưa đúng\\.$"):
            login_user(USER_EMAIL, "DemoPass123")

        request = self._request("POST", "/auth/v1/token")
        self.assertEqual(request["query"], {"grant_type": "password"})

    def test_recovery_http_failure_returns_generic_false_without_logging_email(self) -> None:
        self.recovery_status = 503

        with patch("src.supabase_auth._read_setting", return_value=None):
            with self.assertLogs("src.supabase_auth", level="WARNING") as captured:
                self.assertFalse(request_password_recovery(USER_EMAIL))

        request = self._request("POST", "/auth/v1/recover")
        self.assertEqual(request["query"], {"redirect_to": "http://localhost:8501/?auth=recovery"})
        self.assertTrue(all(USER_EMAIL not in entry for entry in captured.output))
        self.assertTrue(
            any("Password recovery request failed (" in entry for entry in captured.output)
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
