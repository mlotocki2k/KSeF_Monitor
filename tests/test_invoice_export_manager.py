"""
Tests for InvoiceExportManager.

Uses mocked KSeFClient — no real network calls.
Tests cover: key generation, export creation, polling logic,
decryption flow, metadata parsing, and isTruncated handling.
"""

import base64
import io
import json
import os
import zipfile
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.invoice_export_manager import (
    ExportResult,
    InvoiceExportManager,
    STATUS_PROCESSING,
    STATUS_SUCCESS,
    STATUS_EXPIRED,
    STATUS_RANGE_ERROR,
    STATUS_UNKNOWN_ERROR,
    STATUS_CANCELLED,
)
from tests.spec_contract import assert_matches, validate


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_zip_with_metadata(invoices: list) -> bytes:
    """Build _metadata.json inside a zip (uses 'invoices' key per actual implementation)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_metadata.json", json.dumps({"invoices": invoices}))
    return buf.getvalue()


def _spec_package(**overrides):
    """InvoicePackage with every field the spec marks required (spec/openapi.json)."""
    pkg = {"invoiceCount": 1, "size": 1024, "parts": [], "isTruncated": False,
           "compressionType": "Zip"}
    pkg.update(overrides)
    return pkg


def _make_rsa_public_key():
    """Generate a real RSA-2048 public key for encryption tests."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.backends import default_backend
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend(),
    )
    return private_key.public_key()


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_ksef():
    client = MagicMock()
    client.base_url = "https://ksef-test.mf.gov.pl/api"
    client.API_VERSION = "v2"
    client.session_token = "test-session-token"
    return client


@pytest.fixture
def manager(mock_ksef):
    return InvoiceExportManager(mock_ksef)


# ── Unit tests ────────────────────────────────────────────────────────────────

class TestExportResult:
    def test_default_values(self):
        r = ExportResult(success=True)
        assert r.invoices == []
        assert r.is_truncated is False
        assert r.error is None
        assert r.reference_number is None

    def test_failed_result(self):
        r = ExportResult(success=False, error="timeout")
        assert not r.success
        assert r.error == "timeout"


class TestInvoiceExportManagerInit:
    def test_client_attribute(self, mock_ksef):
        mgr = InvoiceExportManager(mock_ksef)
        assert mgr.client is mock_ksef

    def test_constants(self):
        assert InvoiceExportManager.POLL_INTERVAL_BASE == 5
        assert InvoiceExportManager.POLL_MAX_ATTEMPTS == 180
        assert InvoiceExportManager.MAX_RETRY_ON_500 == 3


class TestGenerateExportKeys:
    def test_key_sizes(self, manager):
        manager._sym_key_cert_public_key = _make_rsa_public_key()
        aes_key, iv, enc_key_b64, iv_b64 = manager._generate_export_keys()
        assert len(aes_key) == 32   # AES-256
        assert len(iv) == 16        # CBC IV
        base64.b64decode(enc_key_b64)  # valid base64
        base64.b64decode(iv_b64)

    def test_key_randomness(self, manager):
        manager._sym_key_cert_public_key = _make_rsa_public_key()
        aes1, iv1, _, _ = manager._generate_export_keys()
        aes2, iv2, _, _ = manager._generate_export_keys()
        assert aes1 != aes2
        assert iv1 != iv2

    def test_calls_fetch_cert_when_not_cached(self, manager):
        """_generate_export_keys calls _fetch_sym_key_cert if cache is None."""
        assert manager._sym_key_cert_public_key is None

        def fake_fetch():
            manager._sym_key_cert_public_key = _make_rsa_public_key()

        with patch.object(manager, "_fetch_sym_key_cert", side_effect=fake_fetch) as mock_fetch:
            manager._generate_export_keys()
            mock_fetch.assert_called_once()


class TestParseMetadataZip:
    def test_parses_invoice_list(self, manager):
        # spec: _metadata.json items are InvoiceMetadata (ksefNumber / grossAmount),
        # not the pre-v2 ksefReferenceNumber / grossValue
        invoices = [
            {"ksefNumber": "REF-001", "grossAmount": 1230.00},
            {"ksefNumber": "REF-002", "grossAmount": 500.00},
        ]
        zip_bytes = _make_zip_with_metadata(invoices)
        result = manager._parse_metadata_zip(zip_bytes)
        assert len(result) == 2
        assert result[0]["ksefNumber"] == "REF-001"

    def test_empty_invoice_list(self, manager):
        zip_bytes = _make_zip_with_metadata([])
        result = manager._parse_metadata_zip(zip_bytes)
        assert result == []

    def test_flat_list_format(self, manager):
        """_metadata.json can also be a plain list."""
        invoices = [{"ksefNumber": "REF-003"}]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("_metadata.json", json.dumps(invoices))
        result = manager._parse_metadata_zip(buf.getvalue())
        assert len(result) == 1

    def test_missing_metadata_file_returns_empty(self, manager):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("other.json", '{"foo": "bar"}')
        result = manager._parse_metadata_zip(buf.getvalue())
        assert result == []


class TestDecryptAesCbc:
    def test_roundtrip(self, manager):
        from cryptography.hazmat.primitives.padding import PKCS7
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        key = os.urandom(32)
        iv = os.urandom(16)
        plaintext = b'{"test": "invoice data", "more": "content"}'

        padder = PKCS7(128).padder()
        padded = padder.update(plaintext) + padder.finalize()
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        enc = cipher.encryptor()
        ciphertext = enc.update(padded) + enc.finalize()

        result = manager._decrypt_aes_cbc(ciphertext, key, iv)
        assert result == plaintext

    def test_wrong_key_raises(self, manager):
        from cryptography.hazmat.primitives.padding import PKCS7
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        # Fixed keys: with random ones the wrong-key plaintext ends in valid
        # PKCS7 padding ~1/256 of the time and the test flaked.
        key = bytes(range(32))
        wrong_key = bytes(range(32, 64))
        iv = bytes(16)
        plaintext = b"hello world padding test data xx"

        padder = PKCS7(128).padder()
        padded = padder.update(plaintext) + padder.finalize()
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        enc = cipher.encryptor()
        ciphertext = enc.update(padded) + enc.finalize()

        with pytest.raises(Exception):
            manager._decrypt_aes_cbc(ciphertext, wrong_key, iv)


class TestRunExport:
    def test_returns_failure_when_key_generation_fails(self, manager):
        with patch.object(manager, "_fetch_sym_key_cert", side_effect=RuntimeError("no cert")):
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )
        assert not result.success
        assert "no cert" in (result.error or "")

    def test_returns_failure_when_create_export_returns_none(self, manager):
        manager._sym_key_cert_public_key = _make_rsa_public_key()
        with patch.object(manager, "_create_export", return_value=None):
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )
        assert not result.success
        assert "Failed to create export job" in (result.error or "")

    def test_returns_failure_when_poll_returns_none(self, manager):
        manager._sym_key_cert_public_key = _make_rsa_public_key()
        with patch.object(manager, "_create_export", return_value="REF-123"), \
             patch.object(manager, "_poll_export_status", return_value=None):
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )
        assert not result.success
        assert "polling failed" in (result.error or "")

    def test_returns_failure_on_terminal_export_status(self, manager):
        manager._sym_key_cert_public_key = _make_rsa_public_key()
        # Status dict uses nested structure: {"status": {"code": ...}, "package": {...}}
        expired_response = {"status": {"code": STATUS_EXPIRED, "description": "expired"}}
        with patch.object(manager, "_create_export", return_value="REF-123"), \
             patch.object(manager, "_poll_export_status", return_value=expired_response):
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )
        assert not result.success

    def test_successful_export_with_invoices(self, manager):
        invoices = [{"ksefNumber": "REF-001"}]
        # Correct response structure from _poll_export_status
        success_response = {
            "status": {"code": STATUS_SUCCESS, "description": "success"},
            "package": _spec_package(),
        }
        assert_matches("InvoiceExportStatusResponse", success_response)
        with patch.object(manager, "_create_export", return_value="REF-123"), \
             patch.object(manager, "_poll_export_status", return_value=success_response), \
             patch.object(manager, "_download_and_decrypt", return_value=invoices):
            manager._sym_key_cert_public_key = _make_rsa_public_key()
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )

        assert result.success
        assert len(result.invoices) == 1
        assert result.reference_number == "REF-123"

    def test_is_truncated_captured(self, manager):
        invoices = [{"ksefNumber": "REF-001"}]
        success_response = {
            "status": {"code": STATUS_SUCCESS, "description": "success"},
            "package": _spec_package(
                isTruncated=True,
                lastInvoicingDate="2024-02-15T12:00:00Z",  # spec: date-time with timezone
            ),
        }
        assert_matches("InvoiceExportStatusResponse", success_response)
        with patch.object(manager, "_create_export", return_value="REF-123"), \
             patch.object(manager, "_poll_export_status", return_value=success_response), \
             patch.object(manager, "_download_and_decrypt", return_value=invoices):
            manager._sym_key_cert_public_key = _make_rsa_public_key()
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 3, 31),
            )

        assert result.is_truncated is True
        assert result.last_invoicing_date == "2024-02-15T12:00:00Z"

    def test_fmt_dt_no_timezone(self):
        dt = datetime(2024, 3, 15, 10, 30, 45)
        result = InvoiceExportManager._fmt_dt(dt)
        assert result.endswith("Z")
        assert "2024-03-15" in result


class TestExportCompression:
    """compressionType (KSeF API v2.7.1+) — żądamy Zip, inne formaty odrzucamy."""

    def test_create_export_requests_zip(self, manager, mock_ksef):
        response = MagicMock(status_code=201)
        response.json.return_value = {"referenceNumber": "20260101-EH-ABCDEF1234-ABCDEF1234-AB"}
        assert_matches("ExportInvoicesResponse", response.json.return_value)
        mock_ksef._make_authenticated_request.return_value = response

        ref = manager._create_export(
            "Subject1", datetime(2024, 1, 1), datetime(2024, 1, 31),
            "Invoicing", True, "a2V5", "aXY=",
        )

        assert ref == "20260101-EH-ABCDEF1234-ABCDEF1234-AB"
        payload = mock_ksef._make_authenticated_request.call_args.kwargs["json"]
        assert payload["compressionType"] == "Zip"
        # request body must satisfy InvoiceExportRequest (encryption + filters.dateRange)
        assert not validate("InvoiceExportRequest", payload)

    def _run_with_package(self, manager, package):
        status = {"status": {"code": STATUS_SUCCESS, "description": "ok"}, "package": package}
        with patch.object(manager, "_create_export", return_value="REF-123"), \
             patch.object(manager, "_poll_export_status", return_value=status), \
             patch.object(manager, "_download_and_decrypt", return_value=[{"ksefNumber": "X"}]) as dl:
            manager._sym_key_cert_public_key = _make_rsa_public_key()
            result = manager.run_export(
                subject_type="Subject1",
                date_from=datetime(2024, 1, 1),
                date_to=datetime(2024, 1, 31),
            )
        return result, dl

    def test_package_without_compression_field_is_treated_as_zip(self, manager):
        # PROD 2.6.1 nie zwraca pola — zachowanie jak dotąd (spec 2.10.1 oznacza je jako
        # required, więc ten test celowo sprawdza tolerancję starszego API, nie kontrakt)
        result, dl = self._run_with_package(manager, {"invoiceCount": 1, "parts": []})
        assert result.success
        dl.assert_called_once()

    def test_package_zip_is_accepted(self, manager):
        pkg = _spec_package(compressionType="Zip")
        assert_matches("InvoicePackage", pkg)
        result, _ = self._run_with_package(manager, pkg)
        assert result.success

    def test_null_package_fails_window_without_raising(self, manager):
        # package jest nullable w spec — null nie może wysadzić joba ani udawać pustego sukcesu
        result, dl = self._run_with_package(manager, None)
        assert not result.success
        assert "without package" in result.error
        assert result.reference_number == "REF-123"
        dl.assert_not_called()

    def test_poll_status_with_null_package_does_not_raise(self, manager, mock_ksef):
        # Ścieżka przez prawdziwy polling (nie mock _poll_export_status)
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "status": {"code": STATUS_SUCCESS, "description": "ok"}, "package": None}
        assert_matches("InvoiceExportStatusResponse", response.json.return_value)
        mock_ksef._make_authenticated_request.return_value = response
        data = manager._poll_export_status("REF-1")
        assert data["package"] is None

    def test_package_targz_fails_cleanly(self, manager):
        pkg = _spec_package(compressionType="TarGz")
        assert_matches("InvoicePackage", pkg)
        result, dl = self._run_with_package(manager, pkg)
        assert not result.success
        assert "Unsupported export compression: TarGz" in result.error
        assert result.reference_number == "REF-123"
        dl.assert_not_called()


class TestExportRealCryptoEndToEnd:
    """run_export() against a fake KSeF built from spec-shaped responses, with the REAL
    X.509 parsing, RSA-OAEP key wrap and AES-256-CBC/PKCS7 packages (no crypto mocked)."""

    @staticmethod
    def _http(status, body):
        import requests

        r = requests.Response()
        r.status_code = status
        r._content = json.dumps(body).encode()
        r.headers["Content-Type"] = "application/json"
        return r

    @staticmethod
    def _sym_cert():
        """MF-like cert (KeyUsage, EKU, SAN DNS, CertificatePolicies) for SymmetricKeyEncryption."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KSeF Symmetric Key Encryption")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime(2026, 1, 1, tzinfo=timezone.utc))
            .not_valid_after(datetime(2099, 1, 1, tzinfo=timezone.utc))
            .add_extension(x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=True,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("api.ksef.mf.gov.pl")]),
                           critical=False)
            .add_extension(x509.CertificatePolicies(
                [x509.PolicyInformation(x509.ObjectIdentifier("2.5.29.32.0"), None)]), critical=False)
            .sign(key, hashes.SHA256())
        )
        der = cert.public_bytes(serialization.Encoding.DER)
        return key, base64.b64encode(der).decode()

    def test_run_export_roundtrip(self, mock_ksef):
        import hashlib
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.padding import PKCS7

        rsa_key, cert_b64 = self._sym_cert()
        ref = "20260101-EH-ABCDEF1234-ABCDEF1234-AB"
        invoice = {
            "ksefNumber": "1234567890-20260101-ABCDEF123456-AB", "invoiceNumber": "FV/1/2026",
            "issueDate": "2026-01-01", "invoicingDate": "2026-01-01T10:00:00Z",
            "acquisitionDate": "2026-01-01T10:00:01Z", "permanentStorageDate": "2026-01-01T10:00:02Z",
            "netAmount": 100.0, "grossAmount": 123.0, "vatAmount": 23.0, "currency": "PLN",
        }
        zip_bytes = _make_zip_with_metadata([invoice])
        seen = {}

        def b64sha(data):
            return base64.b64encode(hashlib.sha256(data).digest()).decode()

        def fake_authenticated(method, url, **kw):
            path = url.split("/v2", 1)[1]
            if (method, path) == ("POST", "/invoices/exports"):
                body = kw["json"]
                assert not validate("InvoiceExportRequest", body)
                enc = body["encryption"]
                seen["key"] = rsa_key.decrypt(
                    base64.b64decode(enc["encryptedSymmetricKey"], validate=True),
                    asym_padding.OAEP(mgf=asym_padding.MGF1(hashes.SHA256()),
                                      algorithm=hashes.SHA256(), label=None))
                seen["iv"] = base64.b64decode(enc["initializationVector"], validate=True)
                return self._http(201, {"referenceNumber": ref})
            if (method, path) == ("GET", f"/invoices/exports/{ref}"):
                half = len(zip_bytes) // 2
                plain = [zip_bytes[:half], zip_bytes[half:]]
                seen["cipher"] = []
                parts = []
                for i, chunk in enumerate(plain):
                    padder = PKCS7(128).padder()
                    enc = Cipher(algorithms.AES(seen["key"]), modes.CBC(seen["iv"])).encryptor()
                    ct = enc.update(padder.update(chunk) + padder.finalize()) + enc.finalize()
                    seen["cipher"].append(ct)
                    parts.append({
                        "ordinalNumber": i + 1, "partName": f"part{i}.zip.aes", "method": "GET",
                        "url": f"https://blob.example.invalid/part{i}", "partSize": len(chunk),
                        "partHash": b64sha(chunk), "encryptedPartSize": len(ct),
                        "encryptedPartHash": b64sha(ct), "expirationDate": "2099-01-01T00:00:00Z"})
                body = {"status": {"code": STATUS_SUCCESS, "description": "ok"},
                        "completedDate": "2026-01-01T10:01:00Z",
                        "package": _spec_package(size=len(zip_bytes), parts=parts)}
                assert_matches("InvoiceExportStatusResponse", body)
                return self._http(200, body)
            raise AssertionError(f"unexpected {method} {path}")

        def fake_get(url, **kw):
            idx = int(url.rsplit("part", 1)[1])
            r = MagicMock()
            r.raise_for_status.return_value = None
            r.iter_content.return_value = [seen["cipher"][idx]]
            return r

        certs = [{"certificate": cert_b64, "certificateId": "CID", "publicKeyId": "S" * 44,
                  "validFrom": "2026-01-01T00:00:00Z", "validTo": "2099-01-01T00:00:00Z",
                  "usage": ["SymmetricKeyEncryption"]}]
        assert_matches("PublicKeyCertificate", certs[0])
        mock_ksef._request_with_retry.return_value = self._http(200, certs)
        mock_ksef._make_authenticated_request.side_effect = fake_authenticated

        manager = InvoiceExportManager(mock_ksef)
        with patch("app.invoice_export_manager.requests.get", side_effect=fake_get):
            result = manager.run_export("Subject1", datetime(2026, 1, 1, tzinfo=timezone.utc),
                                        datetime(2026, 1, 31, tzinfo=timezone.utc))

        assert result.success, result.error
        assert result.reference_number == ref
        assert result.invoices == [invoice]
        assert len(seen["key"]) == 32 and len(seen["iv"]) == 16
