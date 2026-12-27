from datetime import datetime, timedelta, timezone
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
import jwt
from jwt import PyJWKClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auth  # noqa: E402
import main  # noqa: E402


SUPABASE_URL = "https://example.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"


def _generate_rsa_pair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


def _generate_ec_pair():
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, private_key.public_key()


class _FakeJWKClient:
    def __init__(self, keys_by_kid):
        self.keys_by_kid = keys_by_kid
        self.calls = 0

    def get_signing_key_from_jwt(self, token: str):
        self.calls += 1
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if kid not in self.keys_by_kid:
            raise PyJWKClientError(f"Signing key {kid!r} not found")
        return SimpleNamespace(key=self.keys_by_kid[kid])


class FastAPIAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rsa_private, cls.rsa_public = _generate_rsa_pair()
        cls.other_rsa_private, _ = _generate_rsa_pair()
        cls.ec_private, cls.ec_public = _generate_ec_pair()

    def setUp(self):
        main.app.dependency_overrides.pop(main.get_current_user, None)
        auth._get_jwk_client.cache_clear()
        self.client = TestClient(main.app)
        self.env_patch = patch.dict(
            os.environ,
            {"SUPABASE_URL": SUPABASE_URL},
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        main.app.dependency_overrides.pop(main.get_current_user, None)
        auth._get_jwk_client.cache_clear()

    def _make_token(
        self,
        *,
        sub: str | None = "user-123",
        iss: str = ISSUER,
        exp_delta: timedelta = timedelta(minutes=15),
        alg: str = "RS256",
        kid: str = "key-1",
        private_key=None,
    ) -> str:
        now = datetime.now(timezone.utc)
        payload: dict[str, object] = {
            "iss": iss,
            "iat": int(now.timestamp()),
            "exp": int((now + exp_delta).timestamp()),
            "email": "user@example.com",
            "role": "authenticated",
        }
        if sub is not None:
            payload["sub"] = sub
        key = private_key or (self.ec_private if alg == "ES256" else self.rsa_private)
        return jwt.encode(payload, key, algorithm=alg, headers={"kid": kid})

    def test_public_endpoints_remain_accessible_without_auth(self):
        home_response = self.client.get("/")
        health_response = self.client.get("/health")

        self.assertEqual(home_response.status_code, 200)
        self.assertEqual(home_response.json(), {"status": "backend running"})
        self.assertEqual(health_response.status_code, 200)
        self.assertEqual(health_response.json(), {"status": "ok"})

    def test_protected_endpoints_reject_missing_authorization_header(self):
        protected_requests = [
            ("GET", "/dataset"),
            ("GET", "/dataset/find?value=alpha"),
            ("POST", "/dataset/analytics", {"json": {}}),
            ("GET", "/dataset/cleaning"),
            ("POST", "/dataset/cleaning/preview", {"json": {"revision": 0, "operation": {}}}),
            ("POST", "/dataset/cleaning/apply", {"json": {"revision": 0, "operation": {}}}),
            ("POST", "/dataset/cleaning/undo", {"json": {"revision": 0}}),
            ("POST", "/dataset/cleaning/reset", {"json": {"revision": 0}}),
            ("GET", "/dataset/cleaning/export"),
            ("POST", "/upload"),
            ("POST", "/upload/image/preview"),
            ("POST", "/upload/image/confirm", {"json": {"preview_id": "abc"}}),
            ("POST", "/upload/image/cancel", {"json": {"preview_id": "abc"}}),
            ("POST", "/api/agent/investigate", {"json": {"question": "Summarize?"}}),
        ]

        for method, path, *extra in protected_requests:
            kwargs = extra[0] if extra else {}
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers.get("www-authenticate"), "Bearer")

    def test_malformed_token_returns_401(self):
        response = self.client.get(
            "/dataset",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        self.assertEqual(response.status_code, 401)

    def test_disallowed_algorithm_returns_401(self):
        hs_token = jwt.encode(
            {
                "sub": "user-123",
                "iss": ISSUER,
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
            },
            "shared-secret-key-with-at-least-32-bytes",
            algorithm="HS256",
        )
        response = self.client.get(
            "/dataset",
            headers={"Authorization": f"Bearer {hs_token}"},
        )
        self.assertEqual(response.status_code, 401)

    def test_invalid_signature_returns_401(self):
        token = self._make_token(private_key=self.other_rsa_private, kid="key-1")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_expired_token_returns_401(self):
        token = self._make_token(exp_delta=timedelta(minutes=-5), kid="key-1")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_invalid_issuer_returns_401(self):
        token = self._make_token(iss="https://evil.supabase.co/auth/v1", kid="key-1")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_missing_subject_returns_401(self):
        token = self._make_token(sub=None, kid="key-1")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_jwks_verification_failure_fails_closed_with_401(self):
        token = self._make_token(kid="unknown-kid")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_missing_supabase_url_fails_closed_with_401(self):
        token = self._make_token(kid="key-1")
        with patch.dict(os.environ, {"SUPABASE_URL": ""}, clear=False):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(response.status_code, 401)

    def test_valid_rs256_and_es256_tokens_allow_protected_endpoint_access(self):
        import pandas as pd

        main.dataset_store.set_dataset(
            pd.DataFrame({"value": [1, 2]}),
            "numbers.csv",
            dataset_id="auth-test-ds",
            user_id="user-ec",
        )
        rsa_token = self._make_token(sub="user-rsa", alg="RS256", kid="rsa-1")
        ec_token = self._make_token(sub="user-ec", alg="ES256", kid="ec-1")
        fake_client = _FakeJWKClient({"rsa-1": self.rsa_public, "ec-1": self.ec_public})

        with patch("auth._get_jwk_client", return_value=fake_client):
            rsa_user = auth.verify_supabase_jwt(rsa_token)
            ec_user = auth.verify_supabase_jwt(ec_token)
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {ec_token}"},
            )

        self.assertEqual(rsa_user.id, "user-rsa")
        self.assertEqual(ec_user.id, "user-ec")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_records"], 2)

    def test_jwks_key_rotation_refreshes_and_verifies_new_key(self):
        rotated_token = self._make_token(sub="user-rotated", alg="ES256", kid="ec-rotated")
        jwk_client = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks.json", cache_jwk_set=True)

        initial_jwks = {
            "keys": [
                {
                    **jwt.algorithms.RSAAlgorithm.to_jwk(self.rsa_public, as_dict=True),
                    "kid": "rsa-1",
                    "use": "sig",
                    "alg": "RS256",
                }
            ]
        }
        rotated_jwks = {
            "keys": [
                *initial_jwks["keys"],
                {
                    **jwt.algorithms.ECAlgorithm.to_jwk(self.ec_public, as_dict=True),
                    "kid": "ec-rotated",
                    "use": "sig",
                    "alg": "ES256",
                },
            ]
        }

        with (
            patch.object(jwk_client, "fetch_data", side_effect=[initial_jwks, rotated_jwks]) as fetch_data,
            patch("auth._get_jwk_client", return_value=jwk_client),
        ):
            user = auth.verify_supabase_jwt(rotated_token)

        self.assertEqual(user.id, "user-rotated")
        self.assertEqual(fetch_data.call_count, 2)

    def test_token_is_never_logged_on_verification_failure(self):
        secret_token = self._make_token(exp_delta=timedelta(minutes=-5), kid="key-1")
        fake_client = _FakeJWKClient({"key-1": self.rsa_public})

        with (
            patch("auth._get_jwk_client", return_value=fake_client),
            self.assertLogs("auth", level="WARNING") as captured,
        ):
            response = self.client.get(
                "/dataset",
                headers={"Authorization": f"Bearer {secret_token}"},
            )

        self.assertEqual(response.status_code, 401)
        joined_logs = "\n".join(captured.output)
        self.assertNotIn(secret_token, joined_logs)
        self.assertNotIn("Bearer", joined_logs)


if __name__ == "__main__":
    unittest.main()
