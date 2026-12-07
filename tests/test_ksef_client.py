"""
Unit tests for KSeFClient
"""

import pytest
import json
import base64
import hashlib
import time
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock, PropertyMock

from app.ksef_client import KSeFClient
from tests.spec_contract import assert_matches, param_names, request_schema

# Spec-shaped (spec/openapi.json) building blocks for mocked KSeF responses.
TOKEN_INFO = {"token": "TOK", "validUntil": "2099-01-01T00:00:00Z"}
REF36 = "20260101-AU-ABCDEF1234-ABCDEF1234-AB"        # ReferenceNumber: exactly 36 chars
CHALLENGE36 = "20260101-CR-ABCDEF1234-ABCDEF1234-AB"  # Challenge: exactly 36 chars
AUTH_INIT = {"referenceNumber": REF36, "authenticationToken": TOKEN_INFO}
CHALLENGE_RESP = {"challenge": CHALLENGE36, "timestamp": "2026-01-01T00:00:00Z",
                  "timestampMs": 1767225600000, "clientIp": "203.0.113.7"}


@pytest.fixture
def client(mock_config):
    """Create KSeFClient with mocked config."""
    return KSeFClient(mock_config)


class TestKSeFClientInit:
    """Tests for KSeFClient initialization."""

    def test_test_environment(self, mock_config):
        """Test environment URL."""
        c = KSeFClient(mock_config)
        assert c.base_url == "https://api-test.ksef.mf.gov.pl"
        assert c.environment == "test"

    def test_session_requests_problem_details_errors(self, mock_config):
        """Client requests consistent application/problem+json error format."""
        c = KSeFClient(mock_config)
        assert c.session.headers.get("X-Error-Format") == "problem-details"

    def test_prod_environment(self, mock_config):
        """Production environment URL."""
        mock_config.config["ksef"]["environment"] = "prod"
        mock_config.get = lambda *keys, default=None: (
            "prod" if keys == ("ksef", "environment") else
            mock_config.config.get(keys[0], {}).get(keys[1]) if len(keys) == 2 else default
        )
        # Rebuild get to properly handle
        original_config = mock_config.config.copy()
        original_config["ksef"]["environment"] = "prod"

        def _get(*keys, default=None):
            value = original_config
            for key in keys:
                if isinstance(key, str) and isinstance(value, dict):
                    value = value.get(key)
                    if value is None:
                        return default
                else:
                    return default
            return value

        mock_config.get = _get
        c = KSeFClient(mock_config)
        assert c.base_url == "https://api.ksef.mf.gov.pl"

    def test_demo_environment(self, mock_config):
        """Demo environment URL."""
        mock_config.config["ksef"]["environment"] = "demo"

        def _get(*keys, default=None):
            value = mock_config.config
            for key in keys:
                if isinstance(key, str) and isinstance(value, dict):
                    value = value.get(key)
                    if value is None:
                        return default
                else:
                    return default
            return value

        mock_config.get = _get
        c = KSeFClient(mock_config)
        assert c.base_url == "https://api-demo.ksef.mf.gov.pl"

    def test_invalid_date_type_falls_back(self, mock_config):
        """Invalid date_type falls back to the default (PermanentStorage)."""
        mock_config.config["monitoring"]["date_type"] = "Invalid"

        def _get(*keys, default=None):
            value = mock_config.config
            for key in keys:
                if isinstance(key, str) and isinstance(value, dict):
                    value = value.get(key)
                    if value is None:
                        return default
                else:
                    return default
            return value

        mock_config.get = _get
        c = KSeFClient(mock_config)
        assert c.date_type == "PermanentStorage"

    def test_missing_date_type_uses_default_without_warning(self, mock_config, caplog):
        mock_config.config["monitoring"].pop("date_type", None)
        with caplog.at_level("WARNING", logger="app.ksef_client"):
            c = KSeFClient(mock_config)
        assert c.date_type == "PermanentStorage"
        assert "Invalid date_type" not in caplog.text


class TestKSeFClientValidateKsefNumber:
    """Tests for _validate_ksef_number()."""

    def test_valid_number(self):
        """Valid KSeF number format."""
        assert KSeFClient._validate_ksef_number("1234567890-20260301-ABCDEF-XY") is True

    def test_valid_number_long_random(self):
        """Valid KSeF number with longer random part."""
        assert KSeFClient._validate_ksef_number("1234567890-20260301-ABCDEF123456-XY") is True

    def test_invalid_nip_length(self):
        """Invalid NIP length."""
        assert KSeFClient._validate_ksef_number("12345-20260301-ABCDEF-XY") is False

    def test_invalid_date_format(self):
        """Invalid date portion."""
        assert KSeFClient._validate_ksef_number("1234567890-2026031-ABCDEF-XY") is False

    def test_too_short_random(self):
        """Random part too short (needs 6+)."""
        assert KSeFClient._validate_ksef_number("1234567890-20260301-ABC-XY") is False

    def test_invalid_suffix(self):
        """Suffix must be 2 alphanumeric chars."""
        assert KSeFClient._validate_ksef_number("1234567890-20260301-ABCDEF-X") is False

    def test_empty_string(self):
        """Empty string is invalid."""
        assert KSeFClient._validate_ksef_number("") is False

    def test_no_separators(self):
        """Number without separators is invalid."""
        assert KSeFClient._validate_ksef_number("123456789020260301ABCDEFXY") is False


class TestKSeFClientExtractApiErrorDetails:
    """Tests for _extract_api_error_details()."""

    def test_problem_json(self):
        """Parse problem+json format."""
        response = MagicMock()
        response.status_code = 401
        response.headers = {"Content-Type": "application/problem+json"}
        response.json.return_value = {
            "reasonCode": "AUTH_EXPIRED",
            "detail": "Token expired",
            "title": "Unauthorized"
        }
        result = KSeFClient._extract_api_error_details(response)
        assert "AUTH_EXPIRED" in result
        assert "Token expired" in result
        assert "401" in result

    def test_exception_response(self):
        """Parse KSeF ExceptionResponse format."""
        response = MagicMock()
        response.status_code = 400
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "exception": {
                "exceptionDetailList": [
                    {
                        "exceptionCode": "22001",
                        "exceptionDescription": "Invalid NIP"
                    }
                ]
            }
        }
        result = KSeFClient._extract_api_error_details(response)
        assert "22001" in result
        assert "Invalid NIP" in result

    def test_fallback_status_only(self):
        """Fallback to status code only."""
        response = MagicMock()
        response.status_code = 500
        response.headers = {"Content-Type": "text/plain"}
        response.json.side_effect = ValueError("not json")
        result = KSeFClient._extract_api_error_details(response)
        assert result == "status=500"

    def test_exception_without_details(self):
        """Exception response without detail list."""
        response = MagicMock()
        response.status_code = 400
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "exception": {
                "serviceName": "InvoiceService",
                "referenceNumber": "REF-123"
            }
        }
        result = KSeFClient._extract_api_error_details(response)
        assert "InvoiceService" in result
        assert "REF-123" in result


class TestKSeFClientForbiddenWithoutTimestamp:
    """v2.8.x: ForbiddenProblemDetails bez wymaganego `timestamp`."""

    def test_403_problem_json_without_timestamp(self):
        response = MagicMock()
        response.status_code = 403
        response.headers = {"Content-Type": "application/problem+json"}
        response.json.return_value = {
            "title": "Forbidden", "status": 403,
            "detail": "Brak uprawnień", "reasonCode": "missing-permissions",
        }
        result = KSeFClient._extract_api_error_details(response)
        assert result == "status=403, reason=missing-permissions, title=Forbidden, detail=Brak uprawnień"

    def test_403_problem_json_minimal(self):
        response = MagicMock()
        response.status_code = 403
        response.headers = {"Content-Type": "application/problem+json"}
        response.json.return_value = {"status": 403}
        assert KSeFClient._extract_api_error_details(response) == "status=403"


class TestKSeFClientSystemWarning:
    """X-System-Warning (KSeF v2.6.0+) — logowany raz na wartość, sanityzowany."""

    def _resp(self, headers):
        r = MagicMock()
        r.status_code = 200
        r.headers = headers
        return r

    # Patch loggera zamiast caplog: alembic env.py (fileConfig) w testach migracji
    # wyłącza istniejące loggery app.*, więc caplog zależałby od kolejności testów.

    @patch("app.ksef_client.logger")
    def test_logs_warning_once_per_value(self, mock_logger, client):
        client.rate_limiter.acquire = MagicMock(return_value=0.0)
        client.session.request = MagicMock(
            return_value=self._resp({"X-System-Warning": "Planned maintenance 2026-10-01"}))
        client._request_with_retry("GET", "https://example.com/a")
        client._request_with_retry("GET", "https://example.com/b")
        mock_logger.warning.assert_called_once_with(
            "KSeF X-System-Warning: %s", "Planned maintenance 2026-10-01")

    @patch("app.ksef_client.logger")
    def test_values_differing_after_cap_are_logged_separately(self, mock_logger, client):
        prefix = "W" * 600
        client._log_system_warning(self._resp({"X-System-Warning": prefix + "-one"}))
        client._log_system_warning(self._resp({"X-System-Warning": prefix + "-two"}))
        assert mock_logger.warning.call_count == 2

    @patch("app.ksef_client.logger")
    def test_no_header_no_log(self, mock_logger, client):
        client._log_system_warning(self._resp({}))
        mock_logger.warning.assert_not_called()

    @patch("app.ksef_client.logger")
    def test_value_sanitized_and_truncated(self, mock_logger, client):
        value = "line1\r\nFAKE LOG ENTRY\x00" + "A" * 2000
        client._log_system_warning(self._resp({"X-System-Warning": value}))
        logged = mock_logger.warning.call_args.args[1]
        assert "\r" not in logged and "\n" not in logged and "\x00" not in logged
        assert logged.startswith("line1  FAKE LOG ENTRY ")
        assert len(logged) == 500


class TestKSeFClientRequestWithRetry:
    """Tests for _request_with_retry() 429 handling."""

    def test_success_no_retry(self, client):
        """Successful request needs no retry."""
        client.rate_limiter.acquire = MagicMock(return_value=0.0)

        mock_response = MagicMock()
        mock_response.status_code = 200
        client.session.request = MagicMock(return_value=mock_response)

        result = client._request_with_retry("GET", "https://example.com")
        assert result.status_code == 200
        assert client.session.request.call_count == 1
        client.rate_limiter.acquire.assert_called_once()

    @patch("app.ksef_client.time.sleep")
    def test_429_retry(self, mock_sleep, client):
        """429 triggers retry with Retry-After header."""
        client.rate_limiter.acquire = MagicMock(return_value=0.0)
        client.rate_limiter.pause_until = MagicMock()

        retry_response = MagicMock()
        retry_response.status_code = 429
        retry_response.headers = {"Retry-After": "5"}
        retry_response.json.return_value = {"status": {"details": []}}

        success_response = MagicMock()
        success_response.status_code = 200

        client.session.request = MagicMock(
            side_effect=[retry_response, success_response]
        )

        result = client._request_with_retry("GET", "https://example.com")
        assert result.status_code == 200
        mock_sleep.assert_called_once_with(5)
        client.rate_limiter.pause_until.assert_called_once_with(5)

    @patch("app.ksef_client.time.sleep")
    def test_429_exhausted(self, mock_sleep, client):
        """Returns 429 after max retries exhausted."""
        client.rate_limiter.acquire = MagicMock(return_value=0.0)
        client.rate_limiter.pause_until = MagicMock()

        retry_response = MagicMock()
        retry_response.status_code = 429
        retry_response.headers = {"Retry-After": "1"}
        retry_response.json.return_value = {"status": {"details": []}}

        client.session.request = MagicMock(return_value=retry_response)

        result = client._request_with_retry("GET", "https://example.com")
        assert result.status_code == 429
        assert client.session.request.call_count == client.MAX_429_RETRIES + 1

    @patch("app.ksef_client.time.sleep")
    def test_429_default_retry_after(self, mock_sleep, client):
        """Uses default retry-after when header missing."""
        client.rate_limiter.acquire = MagicMock(return_value=0.0)
        client.rate_limiter.pause_until = MagicMock()

        retry_response = MagicMock()
        retry_response.status_code = 429
        retry_response.headers = {}
        retry_response.json.return_value = {"status": {"details": []}}

        success_response = MagicMock()
        success_response.status_code = 200

        client.session.request = MagicMock(
            side_effect=[retry_response, success_response]
        )

        client._request_with_retry("GET", "https://example.com")
        mock_sleep.assert_called_once_with(client.DEFAULT_RETRY_AFTER)

    @patch("app.ksef_client.time.sleep")
    def test_429_retry_after_capped(self, mock_sleep, client):
        """Retry-After is capped at MAX_RETRY_AFTER (1800 seconds)."""
        client.rate_limiter.acquire = MagicMock(return_value=0.0)
        client.rate_limiter.pause_until = MagicMock()

        retry_response = MagicMock()
        retry_response.status_code = 429
        retry_response.headers = {"Retry-After": "3600"}
        retry_response.json.return_value = {"status": {"details": []}}

        success_response = MagicMock()
        success_response.status_code = 200

        client.session.request = MagicMock(
            side_effect=[retry_response, success_response]
        )

        client._request_with_retry("GET", "https://example.com")
        mock_sleep.assert_called_once_with(1800)


class TestKSeFClientHandle401Refresh:
    """Tests for _handle_401_refresh()."""

    def test_refresh_succeeds(self, client):
        """Successful refresh returns True."""
        client.refresh_access_token = MagicMock(return_value=True)
        response = MagicMock()
        response.status_code = 401
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {}
        assert client._handle_401_refresh(response) is True

    def test_refresh_fails_reauthenticates(self, client):
        """Failed refresh triggers re-authentication."""
        client.refresh_access_token = MagicMock(return_value=False)
        client.authenticate = MagicMock(return_value=True)
        response = MagicMock()
        response.status_code = 401
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {}
        assert client._handle_401_refresh(response) is True
        client.authenticate.assert_called_once()

    def test_both_fail(self, client):
        """Both refresh and re-auth fail returns False."""
        client.refresh_access_token = MagicMock(return_value=False)
        client.authenticate = MagicMock(return_value=False)
        response = MagicMock()
        response.status_code = 401
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {}
        assert client._handle_401_refresh(response) is False


class TestKSeFClientRefreshToken:
    """Tests for refresh_access_token()."""

    def test_no_refresh_token(self, client):
        """Returns False when no refresh token available."""
        client.refresh_token = None
        assert client.refresh_access_token() is False

    def test_successful_refresh(self, client):
        """Successful token refresh."""
        client.refresh_token = "old-refresh-token"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "accessToken": {"token": "new-access-token",
                            "validUntil": "2099-01-01T00:00:00Z"}
        }
        assert_matches("AuthenticationTokenRefreshResponse", mock_response.json.return_value)
        mock_response.raise_for_status = MagicMock()
        client.session.request = MagicMock(return_value=mock_response)

        assert client.refresh_access_token() is True
        assert client.access_token == "new-access-token"


class TestKSeFClientGetInvoiceXml:
    """Tests for get_invoice_xml()."""

    def test_invalid_ksef_number_rejected(self, client):
        """Invalid KSeF number returns None immediately."""
        result = client.get_invoice_xml("invalid-number")
        assert result is None

    def test_successful_fetch(self, client):
        """Successful XML fetch."""
        client.access_token = "valid-token"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"<Faktura>...</Faktura>"
        mock_response.text = "<Faktura>...</Faktura>"
        header = base64.b64encode(hashlib.sha256(mock_response.content).digest()).decode()
        mock_response.headers = {"x-ms-meta-hash": header}
        mock_response.raise_for_status = MagicMock()
        client.session.request = MagicMock(return_value=mock_response)

        result = client.get_invoice_xml("1234567890-20260301-ABCDEF-XY")
        assert result is not None
        assert result["xml_content"] == "<Faktura>...</Faktura>"
        assert result["sha256_hash"] == header

    def test_not_authenticated(self, client):
        """No access token triggers authentication."""
        client.access_token = None
        client.authenticate = MagicMock(return_value=False)

        result = client.get_invoice_xml("1234567890-20260301-ABCDEF-XY")
        assert result is None
        client.authenticate.assert_called_once()


class TestKSeFClientRevokeSession:
    """Tests for revoke_current_session()."""

    def test_no_token_skips(self, client):
        """No access token skips revocation."""
        client.access_token = None
        client.revoke_current_session()
        # Should not raise

    def test_successful_revoke(self, client):
        """Successful session revocation clears tokens."""
        client.access_token = "token"
        client.refresh_token = "refresh"
        mock_response = MagicMock()
        mock_response.status_code = 204  # spec: DELETE /auth/sessions/current -> 204 No Content
        mock_response.raise_for_status = MagicMock()
        client.session.request = MagicMock(return_value=mock_response)

        client.revoke_current_session()
        assert client.access_token is None
        assert client.refresh_token is None


class TestKSeFClientPublicKeyId:
    """v0.6 — publicKeyId forward-compat for KSeF v2.5.0 public key rotation."""

    @staticmethod
    def _self_signed_cert_b64():
        import base64
        import datetime

        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KSeF Test Key")])
        nb = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(nb)
            .not_valid_after(nb + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256())
        )
        der = cert.public_bytes(serialization.Encoding.DER)
        return base64.b64encode(der).decode()

    @staticmethod
    def _rsa_public_key():
        from cryptography.hazmat.primitives.asymmetric import rsa

        return rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()

    def test_fetch_public_key_stores_id(self, client):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = [
            {
                "certificate": self._self_signed_cert_b64(),
                "certificateId": "CID",
                "publicKeyId": "A" * 44,
                "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                "usage": ["KsefTokenEncryption"],
            }
        ]
        assert_matches("PublicKeyCertificate", resp.json.return_value[0])
        with patch.object(client, "_request_with_retry", return_value=resp):
            client._fetch_public_key()
        assert client._ksef_public_key is not None
        assert client._ksef_public_key_id == "A" * 44

    def test_authenticate_with_token_sends_public_key_id(self, client):
        client._ksef_public_key = self._rsa_public_key()
        client._ksef_public_key_id = "B" * 44
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = dict(AUTH_INIT)
        assert_matches("AuthenticationInitResponse", resp.json.return_value)
        with patch.object(client, "_request_with_retry", return_value=resp) as req:
            client._authenticate_with_token(CHALLENGE36, 123)
        payload = req.call_args.kwargs["json"]
        assert payload["publicKeyId"] == "B" * 44
        assert payload["encryptedToken"]

    def test_authenticate_with_token_omits_id_when_none(self, client):
        client._ksef_public_key = self._rsa_public_key()
        client._ksef_public_key_id = None
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = dict(AUTH_INIT)
        with patch.object(client, "_request_with_retry", return_value=resp) as req:
            client._authenticate_with_token(CHALLENGE36, 123)
        payload = req.call_args.kwargs["json"]
        assert "publicKeyId" not in payload

    def test_fetch_public_key_snapshot_v25_schema(self, client):
        """v2.5.0 PublicKeyCertificate schema (certificateId + publicKeyId): select
        the KsefTokenEncryption cert among several usages and store ITS publicKeyId."""
        cert_b64 = self._self_signed_cert_b64()
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = [
            {
                "certificate": cert_b64, "certificateId": "SYM",
                "publicKeyId": "X" * 44,
                "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                "usage": ["SymmetricKeyEncryption"],
            },
            {
                "certificate": cert_b64, "certificateId": "TOK",
                "publicKeyId": "Y" * 44,
                "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                "usage": ["KsefTokenEncryption"],
            },
        ]
        with patch.object(client, "_request_with_retry", return_value=resp):
            client._fetch_public_key()
        assert client._ksef_public_key is not None
        assert client._ksef_public_key_id == "Y" * 44  # from the token-encryption cert

    def test_fetch_public_key_skips_expired_key(self, client):
        cert_b64 = self._self_signed_cert_b64()
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = [
            {"certificate": cert_b64, "certificateId": "C1", "publicKeyId": "O" * 44,
             "usage": ["KsefTokenEncryption"],
             "validFrom": "2020-01-01T00:00:00Z", "validTo": "2021-01-01T00:00:00Z"},
            {"certificate": cert_b64, "certificateId": "C2", "publicKeyId": "N" * 44,
             "usage": ["KsefTokenEncryption"],
             "validFrom": "2020-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z"},
        ]
        for entry in resp.json.return_value:
            assert_matches("PublicKeyCertificate", entry)
        with patch.object(client, "_request_with_retry", return_value=resp):
            client._fetch_public_key()
        assert client._ksef_public_key_id == "N" * 44

    def test_failed_token_auth_drops_cached_key(self, client):
        client._ksef_public_key = self._rsa_public_key()
        client._ksef_public_key_id = "OLD"
        client.auth_method = "token"
        with patch.object(client, "_get_challenge", return_value=dict(CHALLENGE_RESP)), \
             patch.object(client, "_authenticate_with_token", return_value=None):
            assert client.authenticate() is False
        assert client._ksef_public_key is None and client._ksef_public_key_id is None

    def test_failed_auth_status_drops_cached_key(self, client):
        """KSeF accepts POST /auth/ksef-token (202) and reports a wrong key later."""
        client._ksef_public_key = self._rsa_public_key()
        client._ksef_public_key_id = "OLD"
        client.auth_method = "token"
        with patch.object(client, "_get_challenge", return_value=dict(CHALLENGE_RESP)), \
             patch.object(client, "_authenticate_with_token", return_value=dict(AUTH_INIT)), \
             patch.object(client, "_wait_for_auth_status", return_value=False):
            assert client.authenticate() is False
        assert client._ksef_public_key is None and client._ksef_public_key_id is None


class TestKSeFClientUPO:
    """v0.6 §4 — UPO download (sessions listing + SHA-256 integrity verification)."""

    VALID_KSEF = "1234567890-20240101-ABCDEF123456-AB"

    @staticmethod
    def _resp(json_data=None, content=None, headers=None):
        r = MagicMock()
        r.raise_for_status.return_value = None
        if json_data is not None:
            r.json.return_value = json_data
        if content is not None:
            r.content = content
        r.headers = headers or {}
        return r

    def test_verify_sha256_match(self, client):
        data = b"<UPO/>"
        h = base64.b64encode(hashlib.sha256(data).digest()).decode()
        assert client._verify_sha256(data, h) is True

    def test_verify_sha256_mismatch(self, client):
        assert client._verify_sha256(b"<UPO/>", "deadbeef") is False

    def test_verify_sha256_empty_header(self, client):
        assert client._verify_sha256(b"x", "") is False

    def test_list_sessions_returns_list(self, client):
        session = {
            "referenceNumber": REF36, "status": {"code": 200, "description": "Sesja zakończona"},
            "dateCreated": "2026-01-01T10:00:00Z", "dateUpdated": "2026-01-01T10:05:00Z",
            "totalInvoiceCount": 1, "successfulInvoiceCount": 1, "failedInvoiceCount": 0,
        }
        resp = self._resp(json_data={"sessions": [session]})
        assert_matches("SessionsQueryResponse", resp.json.return_value)
        with patch.object(client, "_make_authenticated_request", return_value=resp) as req:
            out = client.list_sessions("Online")
        assert out == [session]
        assert req.call_args[0][1].endswith("/v2/sessions")
        assert req.call_args.kwargs["params"]["sessionType"] == "Online"

    def test_list_sessions_auth_fail_returns_empty(self, client):
        with patch.object(client, "_make_authenticated_request", return_value=None):
            assert client.list_sessions() == []

    def test_get_session_invoices_returns_list(self, client):
        inv = {
            "ordinalNumber": 1, "referenceNumber": REF36, "ksefNumber": self.VALID_KSEF,
            "invoiceHash": "A" * 43 + "=", "invoicingDate": "2026-01-01T10:00:00Z",
            "upoDownloadUrl": "https://example.invalid/upo",
            "upoDownloadUrlExpirationDate": "2026-01-02T10:00:00Z",
            "status": {"code": 200, "description": "Sukces"},
        }
        resp = self._resp(json_data={"invoices": [inv]})
        assert_matches("SessionInvoicesResponse", resp.json.return_value)
        with patch.object(client, "_make_authenticated_request", return_value=resp) as req:
            out = client.get_session_invoices("S1")
        assert out[0]["ksefNumber"] == self.VALID_KSEF
        assert "/v2/sessions/S1/invoices" in req.call_args[0][1]

    def test_get_invoice_upo_happy_verifies_hash(self, client):
        data = b"<UPO>ok</UPO>"
        h = base64.b64encode(hashlib.sha256(data).digest()).decode()
        resp = self._resp(content=data, headers={"x-ms-meta-hash": h})
        with patch.object(client, "_make_authenticated_request", return_value=resp) as req:
            out = client.get_invoice_upo("S1", self.VALID_KSEF)
        assert out["upo_xml"] == "<UPO>ok</UPO>"
        assert out["hash_verified"] is True
        assert out["sha256_hash"] == h
        assert f"/sessions/S1/invoices/ksef/{self.VALID_KSEF}/upo" in req.call_args[0][1]

    def test_get_invoice_upo_hash_mismatch_returns_none(self, client):
        resp = self._resp(content=b"<UPO/>", headers={"x-ms-meta-hash": "AAAA"})
        with patch.object(client, "_make_authenticated_request", return_value=resp):
            assert client.get_invoice_upo("S1", self.VALID_KSEF) is None

    def test_get_invoice_upo_no_header_unverified(self, client):
        resp = self._resp(content=b"<UPO/>", headers={})
        with patch.object(client, "_make_authenticated_request", return_value=resp):
            out = client.get_invoice_upo("S1", self.VALID_KSEF)
        assert out["hash_verified"] is False
        assert out["upo_xml"] == "<UPO/>"

    def test_get_invoice_upo_invalid_ksef_returns_none(self, client):
        with patch.object(client, "_make_authenticated_request") as req:
            assert client.get_invoice_upo("S1", "bad") is None
            req.assert_not_called()


# ── Spec-shaped HTTP flow with the real cryptography / requests stack ──────────

def _http(status, body=None, headers=None, content=None):
    """Real requests.Response (so .json()/.raise_for_status() behave like production)."""
    import requests

    r = requests.Response()
    r.status_code = status
    r.headers.update(headers or {})
    r._content = content if content is not None else (json.dumps(body).encode() if body is not None else b"")
    if body is not None:
        r.headers.setdefault("Content-Type", "application/json")
    return r


def _mf_like_cert():
    """RSA-2048 key + self-signed X.509 with the extensions KSeF/MF certificates carry
    (KeyUsage, ExtendedKeyUsage, SAN with a DNS name, CertificatePolicies, BasicConstraints).
    cryptography 51 parses these strictly (non-ASCII IA5String, empty SAN/EKU/policies rejected)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "PL"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Ministerstwo Finansow"),
        x509.NameAttribute(NameOID.COMMON_NAME, "KSeF Token Encryption"),
    ])
    nb = datetime(2026, 1, 1, tzinfo=timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(nb).not_valid_after(datetime(2099, 1, 1, tzinfo=timezone.utc))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=False, content_commitment=False, key_encipherment=True,
            data_encipherment=False, key_agreement=False, key_cert_sign=False,
            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH,
                                              ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("api.ksef.mf.gov.pl")]),
                       critical=False)
        .add_extension(x509.CertificatePolicies([
            x509.PolicyInformation(x509.ObjectIdentifier("2.5.29.32.0"), None)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert, base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()


class TestKSeFClientSpecContract:
    """Token login driven by spec/openapi.json-shaped responses at the HTTP layer
    (client.session.request), with REAL RSA-OAEP / X.509 parsing — nothing in the
    crypto path is mocked."""

    @staticmethod
    def _router(cert_b64, calls):
        status_body = {
            "startDate": "2026-01-01T10:00:00Z",
            "authenticationMethodInfo": {"category": {"code": "Token", "rawCode": "Token", "displayName": "Token"}, "code": "token", "displayName": "Token KSeF"},
            "status": {"code": 200, "description": "Uwierzytelnianie zakończone sukcesem"},
        }
        redeem_body = {"accessToken": {"token": "ACCESS", "validUntil": "2099-01-01T00:00:00Z"},
                       "refreshToken": {"token": "REFRESH", "validUntil": "2099-02-01T00:00:00Z"}}
        keys = [{"certificate": cert_b64, "certificateId": "CID", "publicKeyId": "K" * 44,
                 "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                 "usage": ["KsefTokenEncryption"]}]

        def route(method, url, **kwargs):
            calls.append((method, url, kwargs))
            path = url.split("/v2", 1)[1]
            if (method, path) == ("POST", "/auth/challenge"):
                return _http(200, CHALLENGE_RESP)
            if (method, path) == ("GET", "/security/public-key-certificates"):
                return _http(200, keys)
            if (method, path) == ("POST", "/auth/ksef-token"):
                return _http(202, AUTH_INIT)
            if (method, path) == ("GET", f"/auth/rev2/{REF36}"):
                return _http(200, status_body)
            if (method, path) == ("POST", "/auth/token/redeem"):
                return _http(200, redeem_body)
            raise AssertionError(f"unexpected request {method} {path}")

        return route, {"status": status_body, "redeem": redeem_body, "keys": keys}

    def test_response_fixtures_match_spec(self, client):
        _, _, cert_b64 = _mf_like_cert()
        _, bodies = self._router(cert_b64, [])
        assert_matches("AuthenticationChallengeResponse", CHALLENGE_RESP)
        assert_matches("AuthenticationInitResponse", AUTH_INIT)
        assert_matches("AuthenticationOperationStatusResponseRev2", bodies["status"])
        assert_matches("AuthenticationTokensResponse", bodies["redeem"])
        for k in bodies["keys"]:
            assert_matches("PublicKeyCertificate", k)

    def test_token_login_flow_real_rsa_oaep_decrypts(self, client):
        """challenge -> public key (X.509 DER) -> RSA-OAEP(token|timestampMs) -> status -> redeem."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        key, _, cert_b64 = _mf_like_cert()
        calls = []
        route, _ = self._router(cert_b64, calls)
        client.session.request = MagicMock(side_effect=route)

        assert client.authenticate() is True
        assert client.access_token == "ACCESS" and client.refresh_token == "REFRESH"

        sent = next(kw["json"] for m, u, kw in calls if u.endswith("/auth/ksef-token"))
        required = request_schema("/auth/ksef-token", "post")["required"]
        assert set(required) <= set(sent)
        assert sent["challenge"] == CHALLENGE36
        assert sent["publicKeyId"] == "K" * 44
        # the ciphertext must be decryptable ONLY with the matching private key, OAEP/SHA-256/MGF1-SHA-256
        plain = key.decrypt(
            base64.b64decode(sent["encryptedToken"], validate=True),
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        assert plain.decode() == f"test-token-123|{CHALLENGE_RESP['timestampMs']}"
        # spec: status/redeem are called with the temporary authenticationToken as Bearer
        status_call = next(kw for m, u, kw in calls if u.endswith(f"/auth/rev2/{REF36}"))
        assert status_call["headers"]["Authorization"] == f"Bearer {TOKEN_INFO['token']}"

    def test_mf_like_cert_roundtrips_der_and_client_encryption_path(self, client):
        """Cert with KeyUsage/EKU/SAN(DNS)/CertificatePolicies survives cryptography 51's
        strict parser and works through _fetch_public_key + _authenticate_with_token."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.x509 import load_der_x509_certificate
        from cryptography.x509.oid import ExtendedKeyUsageOID

        key, cert, cert_b64 = _mf_like_cert()
        parsed = load_der_x509_certificate(base64.b64decode(cert_b64))
        assert parsed.fingerprint(hashes.SHA256()) == cert.fingerprint(hashes.SHA256())
        assert parsed.extensions.get_extension_for_class(x509.KeyUsage).value.key_encipherment
        assert ExtendedKeyUsageOID.SERVER_AUTH in parsed.extensions.get_extension_for_class(
            x509.ExtendedKeyUsage).value
        san = parsed.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        assert san.get_values_for_type(x509.DNSName) == ["api.ksef.mf.gov.pl"]
        assert len(parsed.extensions.get_extension_for_class(x509.CertificatePolicies).value) == 1

        resp = _http(200, [{"certificate": cert_b64, "certificateId": "CID", "publicKeyId": "K" * 44,
                            "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                            "usage": ["KsefTokenEncryption"]}])
        with patch.object(client, "_request_with_retry", return_value=resp):
            client._fetch_public_key()
        assert client._ksef_public_key is not None

        with patch.object(client, "_request_with_retry", return_value=_http(202, AUTH_INIT)) as req:
            assert client._authenticate_with_token(CHALLENGE36, 42) == AUTH_INIT
        enc = base64.b64decode(req.call_args.kwargs["json"]["encryptedToken"])
        assert len(enc) == 256  # RSA-2048 modulus size
        plain = key.decrypt(enc, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                              algorithm=hashes.SHA256(), label=None))
        assert plain == b"test-token-123|42"

    def test_revoke_session_204_no_body(self, client):
        client.access_token = "ACCESS"
        client.session.request = MagicMock(return_value=_http(204))
        client.revoke_current_session()
        assert client.access_token is None
        method, url = client.session.request.call_args.args[:2]
        assert (method, url.split("/v2", 1)[1]) == ("DELETE", "/auth/sessions/current")

    # -- former deviations of app code from the spec (fixed 2026-12-04) ------------------------

    def test_ksef_token_context_identifier_type_matches_spec_enum(self, client):
        client._ksef_public_key = TestKSeFClientPublicKeyId._rsa_public_key()
        with patch.object(client, "_request_with_retry", return_value=_http(202, AUTH_INIT)) as req:
            client._authenticate_with_token(CHALLENGE36, 1)
        sent = req.call_args.kwargs["json"]
        # encryptedToken is real base64 of random bytes; validate the whole body against the spec
        from tests.spec_contract import validate
        assert validate("InitTokenAuthenticationRequest", sent) == []

    def test_get_current_sessions_reads_spec_items_key(self, client):
        client.access_token = "ACCESS"
        item = {"startDate": "2026-01-01T10:00:00Z",
                "authenticationMethodInfo": {"category": {"code": "Token", "rawCode": "Token", "displayName": "Token"}, "code": "token", "displayName": "Token KSeF"},
                "status": {"code": 200, "description": "ok"}, "referenceNumber": REF36, "isCurrent": True}
        body = {"items": [item]}
        assert_matches("AuthenticationListResponseRev2", body)
        client.session.request = MagicMock(return_value=_http(200, body))
        assert client.get_current_sessions() == [item]
        assert client.session.request.call_args.args[1].endswith("/v2/auth/sessions/rev2")

    def test_list_sessions_date_filters_use_spec_parameter_names(self, client):
        with patch.object(client, "_make_authenticated_request",
                          return_value=_http(200, {"sessions": []})) as req:
            client.list_sessions("Online", date_from="2026-01-01T00:00:00Z",
                                 date_to="2026-01-02T00:00:00Z")
        params = req.call_args.kwargs["params"]
        assert set(params) <= param_names("/sessions", "get", "query")
        assert params["dateCreatedFrom"] == "2026-01-01T00:00:00Z"
        assert params["dateCreatedTo"] == "2026-01-02T00:00:00Z"
        assert "dateFrom" not in params and "dateTo" not in params


# ── KSeF tokens 2027 + auth rev2 (plan 2026-12-04, Tasks 1-2) ─────────────────────────────

# Shaped like a real KSeF token: <reference number>|nip-<NIP>|<64 hex>.
# The reference number is the public MF spec example.
TOKEN_REF = "20251010-EC-1DCE3E3000-12ECB5B36E-45"
TOKEN = f"{TOKEN_REF}|nip-5265877635|" + "ab12" * 16
TOKEN_REF_RE = r"^\d{8}-[A-Z]{2}-[0-9A-F]{10}-[0-9A-F]{10}-[0-9A-F]{2}$"

CATEGORY_TOKEN = {"code": "Token", "rawCode": "Token", "displayName": "Token"}
EXPIRED_DESC = "Uwierzytelnianie zakończone niepowodzeniem z powodu błędnego tokenu"
EXPIRED_DETAIL = "Token poza okresem ważności"


def _auth_status_body(code, description, details=None):
    """AuthenticationOperationStatusResponseRev2 (spec/openapi.json, PROD 2.10.1)."""
    status = {"code": code, "description": description}
    if details is not None:
        status["details"] = details
    body = {
        "startDate": "2026-12-04T10:00:00Z",
        "authenticationMethodInfo": {"category": dict(CATEGORY_TOKEN), "code": "token",
                                     "displayName": "Token KSeF"},
        "status": status,
    }
    assert_matches("AuthenticationOperationStatusResponseRev2", body)
    return body


def _token_status_body(valid_to):
    """TokenStatusResponseRev2 (spec/openapi-test.json, TEST 2.11.0)."""
    ident_type = {"code": "Nip", "rawCode": "Nip", "displayName": "NIP"}
    body = {
        "referenceNumber": TOKEN_REF,
        "authorIdentifier": {"type": dict(ident_type), "value": "5265877635"},
        "contextIdentifier": {"type": dict(ident_type), "value": "5265877635"},
        "description": "Monitor KSeF token",
        "requestedPermissions": [{"code": "InvoiceRead", "rawCode": "InvoiceRead",
                                  "displayName": "Przeglądanie faktur"}],
        "dateCreated": "2026-12-01T10:00:00+00:00",
        "validFrom": "2026-12-01T10:00:00+00:00",
        "validTo": valid_to,
        "status": {"code": "Active", "rawCode": "Active", "displayName": "Token aktywny"},
    }
    assert_matches("TokenStatusResponseRev2", body, spec="openapi-test.json")
    return body


class TestAuthStatusRev2:
    """Task 1: auth status via /auth/rev2/{ref}, readable login errors, sessions rev2."""

    URL = f"https://api-test.ksef.mf.gov.pl/v2/auth/rev2/{REF36}"

    @pytest.fixture(autouse=True)
    def _no_sleep(self):
        with patch("app.ksef_client.time.sleep"):
            yield

    @pytest.fixture
    def tclient(self, client):
        client.token = TOKEN
        client.auth_method = "token"
        client.on_auth_failure = MagicMock()
        return client

    def _wait(self, client, *responses):
        with patch.object(client, "_request_with_retry", side_effect=list(responses)) as req:
            ok = client._wait_for_auth_status(REF36, "AUTHTOK")
        return ok, req

    # -- describe_auth_status ---------------------------------------------------------------

    def test_describe_auth_status_known_code_has_code_description_details_hint(self):
        from app.ksef_client import describe_auth_status

        msg = describe_auth_status(450, EXPIRED_DESC, [EXPIRED_DETAIL, "drugi szczegół"])
        assert msg.startswith("KSeF authentication failed (450: ")
        assert EXPIRED_DESC in msg and EXPIRED_DETAIL in msg and "drugi szczegół" in msg
        assert "—" in msg and "new KSeF token" in msg

    def test_describe_auth_status_unknown_code_has_no_hint(self):
        from app.ksef_client import describe_auth_status

        msg = describe_auth_status(499, "Nowy nieznany błąd", None)
        assert msg.startswith("KSeF authentication failed (499: ")
        assert "Nowy nieznany błąd" in msg
        assert "—" not in msg

    @pytest.mark.parametrize("details", [None, [], [""]])
    def test_describe_auth_status_tolerates_missing_details(self, details):
        from app.ksef_client import describe_auth_status

        msg = describe_auth_status(450, EXPIRED_DESC, details)
        assert "450" in msg and EXPIRED_DESC in msg

    # -- endpoint ---------------------------------------------------------------------------

    def test_last_auth_error_starts_as_none(self, client):
        assert client.last_auth_error is None

    def test_status_poll_uses_rev2_endpoint(self, tclient):
        body = _auth_status_body(200, "Uwierzytelnianie zakończone sukcesem")
        assert body["authenticationMethodInfo"]["category"] == CATEGORY_TOKEN  # object, not string
        tclient.last_auth_error = "stale error from an earlier attempt"

        ok, req = self._wait(tclient, _http(200, body))

        assert ok is True
        assert req.call_count == 1
        assert req.call_args.args[0] == "GET"
        assert req.call_args.args[1] == self.URL
        assert req.call_args.kwargs["headers"]["Authorization"] == "Bearer AUTHTOK"
        assert tclient.last_auth_error is None
        tclient.on_auth_failure.assert_not_called()

    def test_status_poll_keeps_polling_rev2_while_in_progress(self, tclient):
        pending = _auth_status_body(100, "Uwierzytelnianie w toku")
        done = _auth_status_body(200, "Uwierzytelnianie zakończone sukcesem")

        ok, req = self._wait(tclient, _http(200, pending), _http(200, done))

        assert ok is True and req.call_count == 2
        assert all(c.args[1] == self.URL for c in req.call_args_list)

    def test_status_100_then_450_fails_with_description(self, tclient):
        pending = _auth_status_body(100, "Uwierzytelnianie w toku")
        failed = _auth_status_body(450, EXPIRED_DESC, [EXPIRED_DETAIL])

        ok, req = self._wait(tclient, _http(200, pending), _http(200, failed))

        assert ok is False and req.call_count == 2
        assert "450" in tclient.last_auth_error

    # -- readable errors --------------------------------------------------------------------

    def test_status_450_expired_token_is_described(self, tclient):
        body = _auth_status_body(450, EXPIRED_DESC, [EXPIRED_DETAIL])

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        err = tclient.last_auth_error
        assert "450" in err
        assert EXPIRED_DETAIL in err                      # Polish text from MF, intact
        assert "new KSeF token" in err                    # hint
        assert TOKEN not in err and TOKEN_REF not in err
        tclient.on_auth_failure.assert_called_once_with(450)

    def test_status_460_certificate_hint(self, tclient):
        body = _auth_status_body(
            460, "Uwierzytelnianie zakończone niepowodzeniem z powodu błędu certyfikatu",
            ["Certyfikat odwołany"])

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        err = tclient.last_auth_error
        assert "460" in err and "Certyfikat odwołany" in err
        assert "certificate" in err.lower()
        assert "new KSeF token" not in err                # hint is specific to 450
        tclient.on_auth_failure.assert_called_once_with(460)

    def test_status_415_permissions_hint(self, tclient):
        body = _auth_status_body(415, "Uwierzytelnianie zakończone niepowodzeniem",
                                 ["Brak przypisanych uprawnień"])

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        err = tclient.last_auth_error
        assert "415" in err and "Brak przypisanych uprawnień" in err
        assert "permission" in err.lower()
        tclient.on_auth_failure.assert_called_once_with(415)

    @pytest.mark.parametrize("code", [425, 470, 480])
    def test_status_other_known_codes_report_code_and_description(self, tclient, code):
        body = _auth_status_body(code, "Opis statusu testowego", ["Szczegół testowy"])

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        assert str(code) in tclient.last_auth_error
        assert "Opis statusu testowego" in tclient.last_auth_error
        tclient.on_auth_failure.assert_called_once_with(code)

    def test_status_480_blocked_points_to_ministry_contact(self, tclient):
        body = _auth_status_body(480, "Uwierzytelnienie zablokowane",
                                 ["Podejrzenie incydentu bezpieczeństwa."])

        self._wait(tclient, _http(200, body))

        low = tclient.last_auth_error.lower()
        assert "contact" in low or "ministry" in low

    def test_status_unknown_code_uses_description(self, tclient):
        body = _auth_status_body(499, "Zupełnie nowy kod błędu KSeF")

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        assert "499" in tclient.last_auth_error
        assert "Zupełnie nowy kod błędu KSeF" in tclient.last_auth_error
        assert "—" not in tclient.last_auth_error          # no hint for an unknown code
        tclient.on_auth_failure.assert_called_once_with(499)

    # -- sanitising external text -----------------------------------------------------------

    def test_status_details_sanitized(self, tclient, caplog):
        import logging

        caplog.set_level(logging.DEBUG)
        details = [
            "linia1\nlinia2\x1b[31mczerwony\x00koniec",
            f"echo of the secret {TOKEN}",
            f"echo of the reference {TOKEN_REF}",
            "X" * 2000,
        ]
        body = _auth_status_body(450, EXPIRED_DESC + "\r\n\x07", details)

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        err = tclient.last_auth_error
        assert "450" in err
        assert all(ch.isprintable() for ch in err), "control characters must be replaced"
        assert TOKEN not in err and TOKEN_REF not in err
        assert len(err) <= 600
        assert TOKEN not in caplog.text and TOKEN_REF not in caplog.text
        assert all(ch.isprintable() or ch == "\n" for ch in caplog.text.replace("\r", ""))
        tclient.on_auth_failure.assert_called_once_with(450)

    def test_status_unexpected_shape_does_not_raise_or_leak(self, tclient):
        """details of the wrong type (not a list of strings) must not crash the login path."""
        body = _auth_status_body(450, EXPIRED_DESC, [EXPIRED_DETAIL])
        body["status"]["details"] = {"unexpected": TOKEN}

        ok, _ = self._wait(tclient, _http(200, body))

        assert ok is False
        assert TOKEN not in (tclient.last_auth_error or "")

    # -- on_auth_failure accounting ---------------------------------------------------------

    def test_auth_failure_counted_once(self, tclient):
        """401 on a request -> refresh impossible -> re-login ends in 450:
        exactly one on_auth_failure, carrying the KSeF code (not an extra 401)."""
        tclient.access_token = "ACCESS"
        tclient.refresh_token = None
        failed = _auth_status_body(450, EXPIRED_DESC, [EXPIRED_DETAIL])

        def route(method, url, **kwargs):
            if "/auth/rev2/" in url:
                return _http(200, failed)
            return _http(401, {})

        with patch.object(tclient, "_get_challenge", return_value=CHALLENGE_RESP), \
             patch.object(tclient, "_fetch_public_key"), \
             patch.object(tclient, "_authenticate_with_token", return_value=AUTH_INIT), \
             patch.object(tclient, "_request_with_retry", side_effect=route):
            tclient._ksef_public_key = object()
            resp = tclient._make_authenticated_request(
                "GET", f"{tclient.base_url}/v2/invoices/query/metadata", on_failure=None)

        assert resp is None
        tclient.on_auth_failure.assert_called_once_with(450)
        assert "450" in tclient.last_auth_error

    def test_401_is_still_reported_when_authenticate_did_not_report(self, tclient):
        """If authenticate() fails silently (no code reported), the 401 fallback stays."""
        tclient.refresh_access_token = MagicMock(return_value=False)
        tclient.authenticate = MagicMock(return_value=False)
        resp = MagicMock(status_code=401)
        resp.headers = {"Content-Type": "application/json"}
        resp.json.return_value = {}

        assert tclient._handle_401_refresh(resp) is False
        tclient.on_auth_failure.assert_called_once_with(401)

    def test_certificate_flow_reports_ksef_status_code_once(self, tclient):
        tclient.auth_method = "certificate"
        failed = _auth_status_body(
            460, "Uwierzytelnianie zakończone niepowodzeniem z powodu błędu certyfikatu",
            ["Niepoprawny certyfikat"])

        with patch.object(tclient, "_get_challenge", return_value=CHALLENGE_RESP), \
             patch.object(tclient, "_authenticate_with_xades", return_value=AUTH_INIT), \
             patch.object(tclient, "_request_with_retry", return_value=_http(200, failed)):
            assert tclient.authenticate() is False

        tclient.on_auth_failure.assert_called_once_with(460)
        assert "460" in tclient.last_auth_error and "Niepoprawny certyfikat" in tclient.last_auth_error

    def test_authenticate_success_clears_last_auth_error(self, tclient):
        tclient.last_auth_error = "KSeF authentication failed (450: old)"
        ok_body = _auth_status_body(200, "Uwierzytelnianie zakończone sukcesem")

        with patch.object(tclient, "_get_challenge", return_value=CHALLENGE_RESP), \
             patch.object(tclient, "_fetch_public_key"), \
             patch.object(tclient, "_authenticate_with_token", return_value=AUTH_INIT), \
             patch.object(tclient, "_redeem_token", return_value=True), \
             patch.object(tclient, "_request_with_retry", return_value=_http(200, ok_body)):
            tclient._ksef_public_key = object()
            assert tclient.authenticate() is True

        assert tclient.last_auth_error is None
        tclient.on_auth_failure.assert_not_called()

    def test_query_error_carries_auth_reason(self, tclient):
        from app.ksef_client import KSeFQueryError

        failed = _auth_status_body(450, EXPIRED_DESC, [EXPIRED_DETAIL])
        tclient.access_token = None

        with patch.object(tclient, "_get_challenge", return_value=CHALLENGE_RESP), \
             patch.object(tclient, "_fetch_public_key"), \
             patch.object(tclient, "_authenticate_with_token", return_value=AUTH_INIT), \
             patch.object(tclient, "_request_with_retry", return_value=_http(200, failed)):
            tclient._ksef_public_key = object()
            with pytest.raises(KSeFQueryError) as exc:
                tclient.get_invoices_metadata(
                    datetime(2026, 12, 1, tzinfo=timezone.utc),
                    datetime(2026, 12, 2, tzinfo=timezone.utc), "Subject1")

        assert EXPIRED_DETAIL in str(exc.value)
        assert "450" in str(exc.value)
        assert TOKEN not in str(exc.value) and TOKEN_REF not in str(exc.value)

    # -- sessions rev2 ----------------------------------------------------------------------

    def test_current_sessions_use_rev2_items(self, client):
        client.access_token = "ACCESS"
        item = {
            "startDate": "2026-12-04T10:00:00Z",
            "authenticationMethodInfo": {"category": dict(CATEGORY_TOKEN), "code": "token",
                                         "displayName": "Token KSeF"},
            "status": {"code": 200, "description": "Uwierzytelnianie zakończone sukcesem"},
            "referenceNumber": REF36,
            "isCurrent": True,
        }
        body = {"items": [item]}
        assert_matches("AuthenticationListResponseRev2", body)
        client.session.request = MagicMock(return_value=_http(200, body))

        assert client.get_current_sessions() == [item]

        method, url = client.session.request.call_args.args[:2]
        assert (method, url) == ("GET", "https://api-test.ksef.mf.gov.pl/v2/auth/sessions/rev2")
        assert client.session.request.call_args.kwargs["headers"]["Authorization"] == "Bearer ACCESS"


class TestTokenValidity:
    """Task 2: get_token_valid_until() — read validTo of the configured KSeF token."""

    URL = f"https://api-test.ksef.mf.gov.pl/v2/tokens/rev2/{TOKEN_REF}"

    @pytest.fixture
    def tclient(self, client):
        client.token = TOKEN
        client.auth_method = "token"
        client.access_token = "ACCESS"
        client.refresh_token = "REFRESH"
        client.authenticate = MagicMock(return_value=True)
        client.refresh_access_token = MagicMock(return_value=True)
        return client

    @staticmethod
    def _assert_no_relogin(c):
        c.authenticate.assert_not_called()
        c.refresh_access_token.assert_not_called()

    def test_token_reference_fixture_matches_documented_format(self):
        import re
        assert re.fullmatch(TOKEN_REF_RE, TOKEN.split("|")[0])

    def test_valid_until_from_rev2_status(self, tclient):
        body = _token_status_body("2027-11-30T23:00:00+00:00")

        with patch.object(tclient, "_request_with_retry", return_value=_http(200, body)) as req:
            result = tclient.get_token_valid_until()

        assert result == datetime(2027, 11, 30, 23, 0, tzinfo=timezone.utc)
        assert req.call_count == 1                         # one direct request, no login dance
        assert req.call_args.args[:2] == ("GET", self.URL)
        assert req.call_args.kwargs["headers"]["Authorization"] == "Bearer ACCESS"
        assert req.call_args.kwargs["timeout"] == 10
        self._assert_no_relogin(tclient)

    def test_valid_until_seven_digit_fraction(self, tclient):
        """KSeF TEST returns 7 fractional digits + offset (Review Focus 1)."""
        body = _token_status_body("2027-02-05T11:30:53.2815669+00:00")

        with patch.object(tclient, "_request_with_retry", return_value=_http(200, body)):
            result = tclient.get_token_valid_until()

        assert result is not None
        assert result.tzinfo is not None
        assert result.replace(microsecond=0) == datetime(2027, 2, 5, 11, 30, 53, tzinfo=timezone.utc)
        assert result.microsecond // 1000 == 281

    def test_valid_until_zulu_suffix(self, tclient):
        body = _token_status_body("2027-11-30T23:00:00Z")

        with patch.object(tclient, "_request_with_retry", return_value=_http(200, body)):
            assert tclient.get_token_valid_until() == datetime(2027, 11, 30, 23, 0, tzinfo=timezone.utc)

    def test_valid_until_non_utc_offset_is_converted_to_utc(self, tclient):
        from datetime import timedelta

        body = _token_status_body("2027-11-30T23:00:00+01:00")

        with patch.object(tclient, "_request_with_retry", return_value=_http(200, body)):
            result = tclient.get_token_valid_until()

        assert result == datetime(2027, 11, 30, 22, 0, tzinfo=timezone.utc)
        assert result.utcoffset() == timedelta(0)

    def test_valid_until_no_access_token_no_request(self, tclient):
        tclient.access_token = None

        with patch.object(tclient, "_request_with_retry") as req:
            assert tclient.get_token_valid_until() is None

        req.assert_not_called()
        self._assert_no_relogin(tclient)

    def test_valid_until_certificate_auth_returns_none_without_request(self, tclient):
        tclient.auth_method = "certificate"

        with patch.object(tclient, "_request_with_retry") as req:
            assert tclient.get_token_valid_until() is None

        req.assert_not_called()
        self._assert_no_relogin(tclient)

    @pytest.mark.parametrize("bad_token", [
        "abc",                                              # not a KSeF token at all
        "x|y|z",                                            # separators but wrong first segment
        TOKEN_REF,                                          # reference only, no '|' part
        "20251010-ec-1dce3e3000-12ecb5b36e-45|nip-5265877635|" + "ab12" * 16,   # lowercase
        "20251010-EC-1DCE3E3000-12ECB5B36E-4|nip-5265877635|" + "ab12" * 16,    # short last group
        "2025101-EC-1DCE3E3000-12ECB5B36E-45|nip-5265877635|" + "ab12" * 16,    # short date
        "../../x|nip-5265877635|" + "ab12" * 16,            # path traversal attempt in the URL
        "",
        None,
    ])
    def test_valid_until_malformed_token_no_request(self, tclient, bad_token):
        """Review Focus 2: a first segment of another shape never reaches the URL."""
        tclient.token = bad_token

        with patch.object(tclient, "_request_with_retry") as req:
            assert tclient.get_token_valid_until() is None

        req.assert_not_called()
        self._assert_no_relogin(tclient)

    @pytest.mark.parametrize("status", [401, 403, 404, 429, 500])
    def test_valid_until_http_error_returns_none_without_relogin(self, tclient, status):
        with patch.object(tclient, "_request_with_retry", return_value=_http(status, {})) as req:
            assert tclient.get_token_valid_until() is None

        assert req.call_count == 1
        self._assert_no_relogin(tclient)

    def test_valid_until_404_returns_none(self, tclient):
        with patch.object(tclient, "_request_with_retry", return_value=_http(404)):
            assert tclient.get_token_valid_until() is None

    def test_valid_until_network_error_returns_none(self, tclient):
        import requests

        with patch.object(tclient, "_request_with_retry",
                          side_effect=requests.ConnectionError("connection refused")):
            assert tclient.get_token_valid_until() is None
        with patch.object(tclient, "_request_with_retry", side_effect=requests.Timeout("slow")):
            assert tclient.get_token_valid_until() is None
        self._assert_no_relogin(tclient)

    @pytest.mark.parametrize("response", [
        _http(200, content=b"<html>not json</html>"),
        _http(200, []),                                     # JSON, but not an object
        _http(200, {}),                                     # validTo missing
        _http(200, {"validTo": None}),
        _http(200, {"validTo": 1796079600}),                # number instead of string
        _http(200, {"validTo": "not-a-date"}),
        _http(200, {"validTo": "2027-11-30T23:00:00"}),     # no offset -> rejected (aware required)
        _http(200, {"validTo": ""}),
    ])
    def test_valid_until_malformed_response_returns_none(self, tclient, response):
        with patch.object(tclient, "_request_with_retry", return_value=response):
            assert tclient.get_token_valid_until() is None

    def test_valid_until_unexpected_exception_is_swallowed(self, tclient):
        with patch.object(tclient, "_request_with_retry", side_effect=RuntimeError("boom")):
            assert tclient.get_token_valid_until() is None

    def test_valid_until_does_not_log_token_reference(self, tclient, caplog):
        import logging
        import requests

        caplog.set_level(logging.DEBUG)
        body = _token_status_body("2027-11-30T23:00:00+00:00")
        with patch.object(tclient, "_request_with_retry", return_value=_http(200, body)):
            assert tclient.get_token_valid_until() is not None
        with patch.object(tclient, "_request_with_retry", return_value=_http(404)):
            assert tclient.get_token_valid_until() is None
        # transport errors carry the request URL (which holds the reference number)
        err = requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: "
                                       f"/v2/tokens/rev2/{TOKEN_REF}")
        with patch.object(tclient, "_request_with_retry", side_effect=err):
            assert tclient.get_token_valid_until() is None
        with patch.object(tclient, "_request_with_retry", return_value=_http(200, {"validTo": "x"})):
            assert tclient.get_token_valid_until() is None

        assert TOKEN_REF not in caplog.text
        assert TOKEN not in caplog.text
        assert "ab12" * 16 not in caplog.text
