"""
KSeF API Client
Handles authentication and communication with KSeF API v2.2/v2.3
Based on official KSeF API documentation from github.com/CIRFMF/ksef-docs
"""

import logging
import re
import time
import base64
import hashlib
from datetime import datetime, timezone
from typing import Optional, Dict, List
import requests
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives import hashes
from cryptography.x509 import load_der_x509_certificate

# Handle imports for both package and direct execution
try:
    from .rate_limiter import RateLimiter
    from .api.path_params import KSEF_NUMBER_PATTERN as _KSEF_NUMBER_PATTERN
except ImportError:
    from app.rate_limiter import RateLimiter
    from app.api.path_params import KSEF_NUMBER_PATTERN as _KSEF_NUMBER_PATTERN

logger = logging.getLogger(__name__)

# What to do for a failed authentication status (GET /auth/rev2/{referenceNumber}).
_AUTH_STATUS_HINTS = {
    450: "generate a new KSeF token in the KSeF application (validity up to 365 days) and update ksef.token",
    460: "check the certificate (validity, revocation, suspension, trust chain) and replace it if needed",
    415: "the token or certificate has no permission in this NIP context; check the permissions in KSeF",
    425: "the authentication was revoked; log in again or generate a new KSeF token",
    470: "authentication refused; contact the Ministry of Finance (KSeF support)",
    480: "authentication blocked (suspected security incident); contact the Ministry of Finance (KSeF support)",
}
_AUTH_TEXT_MAX_LEN = 400  # description + details from KSeF (external input), before the hint
# First segment of a KSeF token ("<referenceNumber>|<context>|<hash>")
_TOKEN_REF_RE = re.compile(r"\d{8}-[A-Z]{2}-[0-9A-F]{10}-[0-9A-F]{10}-[0-9A-F]{2}")


def _clean_external_text(text: str, secrets=()) -> str:
    """Mask secrets and replace control characters (log injection) in text from KSeF."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return "".join(ch if ch.isprintable() else " " for ch in text)


def describe_auth_status(code: int, description: str, details: Optional[List[str]], *, secrets=()) -> str:
    """Readable message for a failed KSeF authentication status, with a hint for known codes.

    `description`/`details` come from KSeF: control characters are replaced, `secrets`
    (the KSeF token and its reference number) masked, and their length capped.
    """
    parts = [str(description or "").strip()]
    if isinstance(details, list):
        parts += [d.strip() for d in details if isinstance(d, str) and d.strip()]
    text = _clean_external_text("; ".join(p for p in parts if p), secrets)[:_AUTH_TEXT_MAX_LEN]
    message = f"KSeF authentication failed ({code}: {text})"
    hint = _AUTH_STATUS_HINTS.get(code)
    return f"{message} — {hint}" if hint else message


class KSeFQueryError(Exception):
    """Invoice query failed or returned an incomplete result.

    Raised instead of returning a partial/empty list so the caller does not
    advance its last_check past invoices it never received.
    """


class KSeFClient:
    """Client for KSeF API v2.2/v2.3 interactions"""
    
    # API version
    API_VERSION = "v2"
    VALID_DATE_TYPES = {"Issue", "Invoicing", "PermanentStorage"}
    DEFAULT_DATE_TYPE = "PermanentStorage"
    # Rate limit retry settings
    MAX_429_RETRIES = 5
    DEFAULT_RETRY_AFTER = 30  # seconds
    SYSTEM_WARNING_MAX_LEN = 500
    MAX_RETRY_AFTER = 1800  # cap: 30 minutes

    # Pagination settings for metadata queries
    PAGINATION_PAGE_SIZE = 250  # max allowed by KSeF API spec (min=10, max=250)
    # Safety limit for one query incl. all truncation narrowings (KSeF itself
    # truncates at 10,000 per dateRange; narrowing continues past that).
    PAGINATION_MAX_RECORDS = 200_000

    # Mapping from dateType config value to InvoiceMetadata field name
    _DATE_TYPE_TO_FIELD = {
        "Invoicing": "invoicingDate",
        "Issue": "issueDate",
        "PermanentStorage": "permanentStorageDate",
    }
    
    def __init__(self, config):
        """
        Initialize KSeF client
        
        Args:
            config: ConfigManager instance
        """
        self.config = config
        self.environment = config.get("ksef", "environment")
        self.nip = config.get("ksef", "nip")
        self.token = config.get("ksef", "token")

        # Metoda uwierzytelniania: "token" (domyślnie) lub "certificate" (XAdES)
        self.auth_method = (config.get("ksef", "auth_method") or "token").lower()
        cert_cfg = config.get("ksef", "certificate")
        cert_cfg = cert_cfg if isinstance(cert_cfg, dict) else {}
        self.cert_path = cert_cfg.get("path")
        self.cert_password = cert_cfg.get("password")
        self.cert_subject_identifier_type = cert_cfg.get(
            "subject_identifier_type", "certificateSubject"
        )

        # Set base URL based on environment
        if self.environment == "prod":
            self.base_url = "https://api.ksef.mf.gov.pl"
        elif self.environment == "demo":
            self.base_url = "https://api-demo.ksef.mf.gov.pl"
        else:  # test
            self.base_url = "https://api-test.ksef.mf.gov.pl"

        self.access_token = None
        self.refresh_token = None
        self.last_hwm_date: Optional[str] = None
        self.session_reference = None  # Session referenceNumber for UPO endpoints
        self._ksef_public_key = None
        self._ksef_public_key_id = None  # publicKeyId selektora (rotacja kluczy KSeF v2.5.0)
        self.on_auth_failure = None  # Optional callback: on_auth_failure(status_code: int)
        self.last_auth_error: Optional[str] = None  # why the last login failed (None after success)
        self._auth_failure_reported = False  # on_auth_failure already called for this login
        self.prometheus_metrics = None  # Set externally from main.py
        self.session = requests.Session()
        self.session.verify = True  # Explicit TLS certificate verification
        # Spójny format błędów (application/problem+json) także dla 400/429 —
        # _extract_api_error_details parsuje problem+json. (KSeF v2.5.0+)
        self.session.headers["X-Error-Format"] = "problem-details"
        self._seen_system_warnings: set = set()

        # absent key = the default, not an invalid value (no false warning).
        # PermanentStorage: the only date type with KSeF's completeness
        # guarantee (permanentStorageHwmDate) for incremental polling.
        date_type = config.get("monitoring", "date_type") or self.DEFAULT_DATE_TYPE
        if date_type not in self.VALID_DATE_TYPES:
            logger.warning(f"Invalid date_type '{date_type}', falling back to "
                           f"'{self.DEFAULT_DATE_TYPE}'")
            date_type = self.DEFAULT_DATE_TYPE
        self.date_type = date_type

        # Initialize rate limiter with configurable limits
        rl_config = config.get("ksef", "rate_limit") or {}
        self.rate_limiter = RateLimiter(
            per_second=rl_config.get("per_second", 10) if isinstance(rl_config, dict) else 10,
            per_minute=rl_config.get("per_minute", 30) if isinstance(rl_config, dict) else 30,
            per_hour=rl_config.get("per_hour", 120) if isinstance(rl_config, dict) else 120,
        )

        logger.info(f"KSeF client initialized for {self.environment} environment")
        logger.info(f"Base URL: {self.base_url}, date_type: {self.date_type}")

    # Path segment that is an identifier (KSeF number, reference number) —
    # anything with a digit except the API version segment.
    _ID_SEGMENT = re.compile(r"^(?!v\d+$).*\d.*$")

    def _metrics_endpoint(self, url: str) -> str:
        """Bounded Prometheus label for a request URL.

        Identifiers are replaced with {id}: KSeF numbers carry the seller NIP
        and each one would otherwise create a new time series.
        """
        if not url.startswith(self.base_url):
            return "external"
        path = url[len(self.base_url):].split("?")[0]
        return "/".join(
            "{id}" if self._ID_SEGMENT.match(seg) else seg for seg in path.split("/")
        )

    def _request_with_retry(self, method: str, url: str, **kwargs) -> requests.Response:
        """
        Send HTTP request with automatic 429 (Too Many Requests) retry.

        Respects Retry-After header from KSeF API. Retries up to MAX_429_RETRIES times.

        Args:
            method: HTTP method (get, post, delete)
            url: Request URL
            **kwargs: Passed to session.request()

        Returns:
            Response object

        Raises:
            requests.HTTPError: If non-429 error or retries exhausted
        """
        endpoint = self._metrics_endpoint(url)

        for attempt in range(self.MAX_429_RETRIES + 1):
            # Proactive rate limiting — acquire slot before sending request
            wait = self.rate_limiter.acquire()
            if wait > 0:
                logger.debug("Rate limiter waited %.1fs before request", wait)
                if self.prometheus_metrics:
                    self.prometheus_metrics.rate_limit_waits_total.inc()

            # Update rate limiter remaining gauge
            if self.prometheus_metrics:
                remaining = self.rate_limiter.remaining()
                for window_label in ("1s", "60s", "3600s"):
                    self.prometheus_metrics.rate_limit_remaining.labels(window=window_label).set(
                        remaining.get(window_label, 0)
                    )

            start_time = time.monotonic()
            response = self.session.request(method, url, **kwargs)
            elapsed = time.monotonic() - start_time
            self._log_system_warning(response)

            # Record API request metrics
            if self.prometheus_metrics:
                self.prometheus_metrics.api_requests_total.labels(
                    endpoint=endpoint, status_code=str(response.status_code)
                ).inc()
                self.prometheus_metrics.api_response_time.labels(endpoint=endpoint).observe(elapsed)

            if response.status_code != 429:
                return response
            # Parse response body for details (KSeF TooManyRequestsResponse)
            details = ""
            try:
                body = response.json()
                status = body.get("status", {})
                details_list = status.get("details", [])
                if details_list:
                    details = "; ".join(details_list)
            except (ValueError, AttributeError):
                pass
            if attempt == self.MAX_429_RETRIES:
                logger.error("Rate limit exceeded after %d retries. %s", self.MAX_429_RETRIES, details)
                return response
            # Parse Retry-After header (integer seconds or HTTP-date)
            retry_after = self.DEFAULT_RETRY_AFTER
            retry_after_header = response.headers.get("Retry-After")
            if retry_after_header:
                try:
                    retry_after = int(retry_after_header)
                except ValueError:
                    # RFC 7231: Retry-After can be HTTP-date (eg. "Thu, 20 Feb 2026 12:00:00 GMT")
                    from email.utils import parsedate_to_datetime
                    try:
                        retry_date = parsedate_to_datetime(retry_after_header)
                        from datetime import datetime, timezone
                        delta = (retry_date - datetime.now(timezone.utc)).total_seconds()
                        retry_after = max(int(delta), 1)
                    except (ValueError, TypeError):
                        retry_after = self.DEFAULT_RETRY_AFTER
            # a negative or zero value would make time.sleep() raise / spin
            retry_after = max(1, min(retry_after, self.MAX_RETRY_AFTER))
            # Inform rate limiter about server-enforced backoff
            self.rate_limiter.pause_until(retry_after)
            logger.warning("Rate limited (429). Waiting %ds before retry %d/%d. %s",
                           retry_after, attempt + 1, self.MAX_429_RETRIES, details)
            time.sleep(retry_after)
        return response  # unreachable, but satisfies type checker

    def _log_system_warning(self, response: requests.Response) -> None:
        """Log KSeF X-System-Warning header (v2.6.0+) once per distinct value."""
        raw = response.headers.get("X-System-Warning")
        if not raw:
            return
        # Dedup po pełnej wartości (skrót), żeby obcięcie nie zlewało różnych ostrzeżeń
        digest = hashlib.sha256(str(raw).encode("utf-8", "replace")).hexdigest()
        if digest in self._seen_system_warnings:
            return
        self._seen_system_warnings.add(digest)
        # Nagłówek pochodzi z zewnątrz — bez znaków sterujących (log injection), z limitem długości
        value = "".join(ch if ch.isprintable() else " " for ch in str(raw))
        logger.warning("KSeF X-System-Warning: %s", value[: self.SYSTEM_WARNING_MAX_LEN])

    API_ERROR_DETAILS_MAX_LEN = 1000

    @classmethod
    def _extract_api_error_details(cls, response: requests.Response) -> str:
        """Error details for logging — response text is external input, so
        control characters are replaced (log injection) and length is capped."""
        try:
            text = cls._format_api_error_details(response)
        except Exception:
            text = f"status={getattr(response, 'status_code', '?')}"
        text = "".join(ch if ch.isprintable() else " " for ch in text)
        return text[: cls.API_ERROR_DETAILS_MAX_LEN]

    @staticmethod
    def _format_api_error_details(response: requests.Response) -> str:
        """
        Extract human-readable error details from KSeF API error response.

        Tries formats in order:
        1. application/problem+json (KSeF v2.2.0/v2.3.0): reasonCode, detail, title
        2. KSeF ExceptionResponse: exceptionCode, exceptionDescription
        3. Fallback: status=XXX
        """
        status = response.status_code
        content_type = response.headers.get("Content-Type", "")

        try:
            body = response.json()
        except (ValueError, AttributeError):
            return f"status={status}"

        # Format 1: application/problem+json (KSeF v2.2.0/v2.3.0 for 401/403)
        if "problem+json" in content_type:
            reason = body.get("reasonCode", "")
            detail = body.get("detail", "")
            title = body.get("title", "")
            parts = [f"status={status}"]
            if reason:
                parts.append(f"reason={reason}")
            if title:
                parts.append(f"title={title}")
            if detail:
                parts.append(f"detail={detail}")
            return ", ".join(parts)

        # Format 2: KSeF ExceptionResponse (standard for 400/4xx)
        exception = body.get("exception")
        if isinstance(exception, dict):
            details_list = exception.get("exceptionDetailList", [])
            if details_list:
                parts = []
                for d in details_list[:3]:
                    code = d.get("exceptionCode", "")
                    desc = d.get("exceptionDescription", "")
                    extra = d.get("details", [])
                    entry = f"[{code}] {desc}"
                    if extra:
                        entry += f" ({'; '.join(str(x) for x in extra[:2])})"
                    parts.append(entry)
                return f"status={status}, KSeF: {' | '.join(parts)}"
            service_name = exception.get("serviceName", "")
            ref = exception.get("referenceNumber", "")
            return f"status={status}, service={service_name}, ref={ref}"

        # Format 3: fallback
        return f"status={status}"

    def _make_authenticated_request(self, method: str, url: str,
                                     on_failure=None, **kwargs) -> Optional[requests.Response]:
        """
        Make an authenticated HTTP request with automatic 401 token refresh.

        Adds Authorization header, sends request via _request_with_retry(),
        and retries once if 401 (expired token) with automatic refresh.

        Args:
            method: HTTP method (GET, POST, DELETE)
            url: Request URL
            on_failure: Value to return if auth fails (default None)
            **kwargs: Passed to _request_with_retry() (json, params, timeout, etc.)

        Returns:
            Response object, or on_failure if authentication cannot be recovered
        """
        if not self.access_token:
            if not self.authenticate():
                return on_failure

        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {self.access_token}"

        response = self._request_with_retry(method, url, headers=headers, **kwargs)

        if response.status_code == 401:
            if not self._handle_401_refresh(response):
                return on_failure
            headers["Authorization"] = f"Bearer {self.access_token}"
            response = self._request_with_retry(method, url, headers=headers, **kwargs)

        return response

    def _handle_401_refresh(self, response: requests.Response) -> bool:
        """
        Handle 401 Unauthorized by refreshing or re-authenticating.

        Returns:
            True if token was successfully refreshed, False otherwise
        """
        logger.warning("Access token expired (%s), refreshing...",
                        self._extract_api_error_details(response))
        if self.refresh_access_token():
            return True
        self._auth_failure_reported = False
        if self.authenticate():
            return True
        logger.error("Re-authentication failed")
        if not self._auth_failure_reported:  # count one failed login once (e.g. 450, not 450 + 401)
            self._report_auth_failure(401)
        return False

    def _report_auth_failure(self, status_code: int) -> None:
        self._auth_failure_reported = True
        if self.on_auth_failure:
            self.on_auth_failure(status_code)

    def _token_secrets(self) -> List[str]:
        """The KSeF token and its reference number — masked in text from KSeF."""
        if not isinstance(self.token, str) or not self.token:
            return []
        return [self.token, self.token.split("|", 1)[0]]

    def _auth_failed_message(self, prefix: str) -> str:
        return f"{prefix} — {self.last_auth_error}" if self.last_auth_error else prefix

    def authenticate(self) -> bool:
        """
        Authenticate with KSeF API.

        Dispatches by configured auth method (`ksef.auth_method`):
          - "token" (default): Challenge -> KSeF Token (RSA-OAEP) -> Poll Status -> Redeem
          - "certificate": Challenge -> XAdES-signed AuthTokenRequest -> Poll Status -> Redeem

        Returns:
            True if authentication successful, False otherwise
        """
        self.last_auth_error = None
        self._auth_failure_reported = False
        if self.auth_method == "certificate":
            return self._authenticate_certificate_flow()
        try:
            # Step 1: Get authentication challenge (returns challenge + timestampMs)
            challenge_data = self._get_challenge()
            if not challenge_data:
                logger.error("Failed to get authentication challenge")
                return False

            challenge = challenge_data.get("challenge")
            timestamp_ms = challenge_data.get("timestampMs")
            logger.info(f"Got authentication challenge: {challenge[:10]}...")

            # Step 2: Fetch KSeF public key if not cached
            if not self._ksef_public_key:
                self._fetch_public_key()

            # Step 3: Encrypt token and authenticate
            auth_result = self._authenticate_with_token(challenge, timestamp_ms)
            if not auth_result:
                logger.error("Failed to authenticate with token")
                # the key may have been retired — fetch it again next time
                self._ksef_public_key = None
                self._ksef_public_key_id = None
                return False

            reference_number = auth_result.get("referenceNumber")
            authentication_token = auth_result.get("authenticationToken", {}).get("token")

            # Step 4: Poll status using the temporary authenticationToken
            if not self._wait_for_auth_status(reference_number, authentication_token):
                logger.error("Authentication status check failed")
                # KSeF reports a bad encryption key asynchronously (status 4xx)
                self._ksef_public_key = None
                self._ksef_public_key_id = None
                return False

            # Step 5: Redeem for accessToken + refreshToken
            if not self._redeem_token(authentication_token):
                logger.error("Failed to redeem access token")
                return False

            logger.info(f"Authentication successful (session: {reference_number})")
            return True

        except Exception as e:
            logger.error(f"Authentication failed: {e}")
            self._ksef_public_key = None
            self._ksef_public_key_id = None
            if not self._auth_failure_reported:
                self._report_auth_failure(0)
            return False

    def _authenticate_certificate_flow(self) -> bool:
        """
        Authenticate with KSeF using a certificate (XAdES signature).
        Full flow: Challenge -> XAdES-signed AuthTokenRequest -> Poll Status -> Redeem

        Returns:
            True if authentication successful, False otherwise
        """
        try:
            # Step 1: Get authentication challenge
            challenge_data = self._get_challenge()
            if not challenge_data:
                logger.error("Failed to get authentication challenge")
                return False

            challenge = challenge_data.get("challenge")
            logger.info(f"Got authentication challenge: {challenge[:10]}...")

            # Step 2: Build + sign AuthTokenRequest, submit XAdES signature
            auth_result = self._authenticate_with_xades(challenge)
            if not auth_result:
                logger.error("Failed to authenticate with certificate (XAdES)")
                return False

            reference_number = auth_result.get("referenceNumber")
            authentication_token = auth_result.get("authenticationToken", {}).get("token")

            # Step 3: Poll status using the temporary authenticationToken
            if not self._wait_for_auth_status(reference_number, authentication_token):
                logger.error("Authentication status check failed")
                return False

            # Step 4: Redeem for accessToken + refreshToken
            if not self._redeem_token(authentication_token):
                logger.error("Failed to redeem access token")
                return False

            logger.info(f"Certificate authentication successful (session: {reference_number})")
            return True

        except Exception as e:
            logger.error(f"Certificate authentication failed: {e}")
            if not self._auth_failure_reported:
                self._report_auth_failure(0)
            return False

    def _authenticate_with_xades(self, challenge: str) -> Optional[Dict]:
        """
        Authenticate using a certificate-signed AuthTokenRequest.
        Endpoint: POST /v2/auth/xades-signature  (Content-Type: application/xml)

        Builds AuthTokenRequest (auth v2-1 schema), signs it with XAdES-BES
        (enveloped, RSA-SHA256) using the configured PKCS#12 certificate, and
        submits the signed XML.

        Args:
            challenge: Challenge string from /auth/challenge response

        Returns:
            Auth result dict with referenceNumber and authenticationToken, or None
        """
        try:
            # Import leniwy — signxml potrzebny tylko przy logowaniu certyfikatem
            try:
                from .xades_signer import build_signed_auth_request
            except ImportError:
                from app.xades_signer import build_signed_auth_request

            if not self.cert_path:
                logger.error("Certificate auth selected but ksef.certificate.path is not set")
                return None

            try:
                with open(self.cert_path, "rb") as cert_file:
                    p12_bytes = cert_file.read()
            except OSError as e:
                logger.error(f"Failed to read certificate file: {e}")
                return None

            signed_xml = build_signed_auth_request(
                challenge=challenge,
                nip=self.nip,
                p12_bytes=p12_bytes,
                password=self.cert_password,
                subject_identifier_type=self.cert_subject_identifier_type,
            )

            url = f"{self.base_url}/{self.API_VERSION}/auth/xades-signature"
            headers = {"Content-Type": "application/xml"}

            response = self._request_with_retry(
                "POST", url, data=signed_xml, headers=headers, timeout=30
            )
            response.raise_for_status()

            return response.json()

        except ValueError as e:
            # Błąd certyfikatu / budowy podpisu (np. złe hasło) — bez stack trace z materiałem klucza
            logger.error(f"Certificate signing failed: {e}")
            return None
        except Exception as e:
            logger.error(f"XAdES authentication failed: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return None

    def _get_challenge(self) -> Optional[Dict]:
        """
        Get authentication challenge from KSeF
        Endpoint: POST /v2/auth/challenge

        Returns:
            Dict with 'challenge' and 'timestampMs', or None if failed
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/challenge"

            payload = {
                "contextIdentifier": {
                    "type": "nip",
                    "value": self.nip
                }
            }

            response = self._request_with_retry("POST", url, json=payload, timeout=30)
            response.raise_for_status()

            data = response.json()
            logger.info(f"Challenge received: timestamp={data.get('timestamp')}")
            return data

        except Exception as e:
            logger.error(f"Failed to get challenge: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return None

    def _fetch_public_key(self):
        """
        Fetch KSeF public key for token encryption
        Endpoint: GET /v2/security/public-key-certificates (no auth required)

        Filters for certificate with usage KsefTokenEncryption and caches the public key.
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/security/public-key-certificates"

            response = self._request_with_retry("GET", url, timeout=30)
            response.raise_for_status()

            certificates = response.json()
            now = datetime.now(timezone.utc)
            for cert in certificates:
                if "KsefTokenEncryption" in cert.get("usage", []):
                    # skip keys outside their validity window (key rotation)
                    try:
                        valid_from = datetime.fromisoformat(cert.get("validFrom", "").replace("Z", "+00:00"))
                        valid_to = datetime.fromisoformat(cert.get("validTo", "").replace("Z", "+00:00"))
                        if not (valid_from <= now <= valid_to):
                            continue
                    except (ValueError, AttributeError, TypeError):
                        pass  # no/invalid dates — use the key as before
                    cert_der = base64.b64decode(cert["certificate"])
                    x509_cert = load_der_x509_certificate(cert_der)
                    self._ksef_public_key = x509_cert.public_key()
                    # publicKeyId — selektor klucza przy rotacji (KSeF v2.5.0);
                    # wysyłany w /auth/ksef-token, by KSeF wiedział którym kluczem odszyfrować
                    self._ksef_public_key_id = cert.get("publicKeyId")
                    logger.info("KSeF public key fetched successfully")
                    return

            raise ValueError("No certificate with KsefTokenEncryption usage found")

        except Exception as e:
            logger.error(f"Failed to fetch public key: {e}")
            raise

    def _authenticate_with_token(self, challenge: str, timestamp_ms: int) -> Optional[Dict]:
        """
        Authenticate using KSeF token
        Endpoint: POST /v2/auth/ksef-token

        Plaintext: {token}|{timestampMs}
        Encrypted with RSA-OAEP (SHA-256 / MGF1-SHA-256) using KSeF public key, then base64-encoded.

        Args:
            challenge: Challenge string from /auth/challenge response
            timestamp_ms: timestampMs from /auth/challenge response

        Returns:
            Auth result dict with referenceNumber and authenticationToken, or None
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/ksef-token"

            headers = {
                "Content-Type": "application/json"
            }

            # Encrypt: token|timestampMs with RSA-OAEP using KSeF public key
            plaintext = f"{self.token}|{timestamp_ms}".encode("utf-8")
            encrypted = self._ksef_public_key.encrypt(
                plaintext,
                asym_padding.OAEP(
                    mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None
                )
            )
            encrypted_token_b64 = base64.b64encode(encrypted).decode()

            payload = {
                "challenge": challenge,
                "contextIdentifier": {
                    "type": "Nip",
                    "value": self.nip
                },
                "encryptedToken": encrypted_token_b64
            }

            # Forward-compat z rotacją kluczy (KSeF v2.5.0): wskaż klucz użyty do
            # szyfrowania. Pole opcjonalne/nullable — wysyłamy tylko gdy znamy id
            # (pre-2.5 środowiska bez rotacji nadal działają bez niego).
            if self._ksef_public_key_id:
                payload["publicKeyId"] = self._ksef_public_key_id

            response = self._request_with_retry("POST", url, json=payload, headers=headers, timeout=30)
            response.raise_for_status()

            return response.json()

        except Exception as e:
            logger.error(f"Token authentication failed: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return None

    def _wait_for_auth_status(self, reference_number: str, authentication_token: str, max_attempts: int = 15) -> bool:
        """
        Wait for authentication to complete with exponential backoff.
        Endpoint: GET /v2/auth/rev2/{referenceNumber} (GET /v2/auth/{referenceNumber} is
        deprecated, sunset 15.06.2027). A failed status sets `last_auth_error` and reports
        the KSeF status code (e.g. 450, 460) once via `on_auth_failure`.
        Requires Bearer authenticationToken (temporary token from ksef-token response)

        Backoff: 1s, 2s, 4s, 8s, 10s, 10s... (base=1, max=10)

        Args:
            reference_number: Reference number from ksef-token response
            authentication_token: Temporary token from ksef-token response
            max_attempts: Maximum number of status check attempts

        Returns:
            True if authentication completed successfully
        """
        url = f"{self.base_url}/{self.API_VERSION}/auth/rev2/{reference_number}"

        headers = {
            "Authorization": f"Bearer {authentication_token}"
        }

        for attempt in range(max_attempts):
            try:
                response = self._request_with_retry("GET", url, headers=headers, timeout=30)
                response.raise_for_status()

                data = response.json()
                status = data.get("status") or {}
                processing_code = status.get("code")

                if processing_code == 200:
                    method_info = data.get("authenticationMethodInfo")
                    if method_info:
                        logger.debug("Authentication method: category=%s, code=%s",
                                     self._method_category(method_info), method_info.get("code"))
                    self.last_auth_error = None
                    logger.info("Authentication completed successfully")
                    return True
                elif processing_code == 100:
                    delay = min(1 * (2 ** attempt), 10)
                    logger.debug(f"Authentication in progress (attempt {attempt + 1}/{max_attempts}), retry in {delay}s...")
                    time.sleep(delay)
                else:
                    self.last_auth_error = describe_auth_status(
                        processing_code, status.get("description"), status.get("details"),
                        secrets=self._token_secrets())
                    logger.error(self.last_auth_error)
                    self._report_auth_failure(processing_code if isinstance(processing_code, int) else 0)
                    return False

            except Exception as e:
                logger.error(f"Status check failed: {e}")
                if attempt < max_attempts - 1:
                    delay = min(1 * (2 ** attempt), 10)
                    time.sleep(delay)
                else:
                    return False

        logger.error("Authentication timeout")
        return False

    @staticmethod
    def _method_category(method_info: Dict) -> Optional[str]:
        """rev2: category is an object {code, rawCode, displayName}; the old revision used a string."""
        category = method_info.get("category")
        return category.get("code") if isinstance(category, dict) else category

    def _redeem_token(self, authentication_token: str) -> bool:
        """
        Redeem authentication for access and refresh tokens
        Endpoint: POST /v2/auth/token/redeem
        No body — Bearer authenticationToken in header.

        Response shape: { "accessToken": { "token": "...", "validUntil": "..." },
                          "refreshToken": { "token": "...", "validUntil": "..." } }

        Args:
            authentication_token: Temporary token from ksef-token response

        Returns:
            True if tokens obtained successfully
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/token/redeem"

            headers = {
                "Authorization": f"Bearer {authentication_token}"
            }

            response = self._request_with_retry("POST", url, headers=headers, timeout=30)
            response.raise_for_status()

            data = response.json()
            self.access_token = data.get("accessToken", {}).get("token")
            self.refresh_token = data.get("refreshToken", {}).get("token")

            if not self.access_token:
                logger.error("No access token in response")
                return False

            logger.info("Access token obtained successfully")
            return True

        except Exception as e:
            logger.error(f"Token redemption failed: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return False

    def refresh_access_token(self) -> bool:
        """
        Refresh access token using refresh token
        Endpoint: POST /api/v2/auth/token/refresh
        
        Returns:
            True if token refreshed successfully
        """
        if not self.refresh_token:
            logger.error("No refresh token available")
            return False
        
        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/token/refresh"
            
            headers = {
                "Authorization": f"Bearer {self.refresh_token}"
            }
            
            response = self._request_with_retry("POST", url, headers=headers, timeout=30)
            response.raise_for_status()

            data = response.json()
            self.access_token = data.get("accessToken", {}).get("token")

            logger.info("Access token refreshed successfully")
            return True
            
        except Exception as e:
            logger.error(f"Token refresh failed: {e}")
            return False
    
    def get_invoices_metadata(self, date_from: datetime, date_to: datetime, subject_type: str) -> List[Dict]:
        """
        Get invoice metadata from KSeF with full pagination support.
        Endpoint: POST /v2/invoices/query/metadata

        Pagination algorithm (per KSeF API spec):
        - hasMore=false: done
        - hasMore=true, isTruncated=false: increment pageOffset
        - hasMore=true, isTruncated=true: narrow dateRange.from to last
          invoice's date, reset pageOffset=0 (10,000 record limit hit)

        Args:
            date_from: Start date for invoice search
            date_to: End date for invoice search
            subject_type: Single subjectType value (e.g. Subject1, Subject2)

        Returns:
            List of invoice metadata dictionaries (complete for the date range)

        Raises:
            KSeFQueryError: authentication, transport or API failure, or a
                result that cannot be fetched completely. Never returns a
                partial list — the caller must not advance its state then.
        """
        try:
            # Ensure we're authenticated
            if not self.access_token:
                if not self.authenticate():
                    raise KSeFQueryError(
                        self._auth_failed_message("Cannot query invoices: authentication failed"))

            url = f"{self.base_url}/{self.API_VERSION}/invoices/query/metadata"

            # Format dates for KSeF API (ISO 8601 in UTC)
            if date_from.tzinfo is not None:
                from datetime import timezone
                date_from_utc = date_from.astimezone(timezone.utc)
                date_to_utc = date_to.astimezone(timezone.utc)
            else:
                date_from_utc = date_from
                date_to_utc = date_to

            date_from_str = date_from_utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            date_to_str = date_to_utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

            # Request body contains filters (pageSize/pageOffset are query params per spec)
            payload = {
                "subjectType": subject_type,
                "dateRange": {
                    "dateType": self.date_type,
                    "from": date_from_str,
                    "to": date_to_str
                }
            }

            logger.info("Querying invoices [%s] from %s to %s", subject_type, date_from_str, date_to_str)

            all_invoices: List[Dict] = []
            # permanentStorageHwmDate (PermanentStorage queries only): below it
            # the result set is complete; the caller resumes from it.
            self.last_hwm_date = None
            page_offset = 0
            current_from_str = date_from_str
            date_field = self._DATE_TYPE_TO_FIELD.get(self.date_type, "invoicingDate")

            while len(all_invoices) < self.PAGINATION_MAX_RECORDS:
                params = {
                    "pageSize": self.PAGINATION_PAGE_SIZE,
                    "pageOffset": page_offset,
                    "sortOrder": "Asc"
                }

                # Update dateRange.from for truncation narrowing
                payload["dateRange"]["from"] = current_from_str

                response = self._make_authenticated_request(
                    "POST", url, on_failure=all_invoices,
                    headers={"Content-Type": "application/json"},
                    json=payload, params=params, timeout=30
                )

                # If auth failed, _make_authenticated_request returns on_failure (all_invoices)
                if response is all_invoices:
                    raise KSeFQueryError(self._auth_failed_message(
                        "Cannot query invoices: authentication failed during pagination"))

                response.raise_for_status()

                data = response.json()
                page_invoices = data.get("invoices", [])
                hwm = data.get("permanentStorageHwmDate")
                if hwm and (self.last_hwm_date is None or hwm < self.last_hwm_date):
                    self.last_hwm_date = hwm  # most conservative value across pages
                has_more = data.get("hasMore", False)
                is_truncated = data.get("isTruncated", False)

                all_invoices.extend(page_invoices)

                logger.info(
                    "Page %d: %d invoices (total: %d, hasMore: %s, isTruncated: %s)",
                    page_offset, len(page_invoices), len(all_invoices),
                    has_more, is_truncated
                )

                if not has_more:
                    break
                if not page_invoices:
                    # hasMore with an empty page would page forever
                    raise KSeFQueryError("hasMore=true with an empty page — cannot continue")

                if is_truncated:
                    # Hit 10,000 record limit — narrow dateRange using last record's date
                    if not page_invoices:
                        raise KSeFQueryError(
                            "isTruncated=true but no invoices returned — cannot continue"
                        )
                    last_invoice = page_invoices[-1]
                    last_date = last_invoice.get(date_field)
                    if not last_date:
                        raise KSeFQueryError(
                            f"Cannot narrow dateRange: field '{date_field}' missing in last invoice"
                        )
                    if last_date == current_from_str:
                        # >10,000 invoices share one timestamp — narrowing cannot progress
                        raise KSeFQueryError(
                            f"Cannot narrow dateRange past {last_date} (truncated result)"
                        )
                    logger.info(
                        "Truncation limit reached — narrowing dateRange.from to %s (field: %s)",
                        last_date, date_field
                    )
                    current_from_str = last_date
                    page_offset = 0
                else:
                    # More pages available — increment pageOffset
                    page_offset += 1

            else:
                # Loop ended on the safety limit, not on hasMore=false
                raise KSeFQueryError(
                    f"Safety limit reached: {len(all_invoices)} records fetched "
                    f"(max: {self.PAGINATION_MAX_RECORDS}) — result incomplete"
                )

            logger.info("Found %d invoice(s) total", len(all_invoices))
            return all_invoices

        except KSeFQueryError as e:
            logger.error("Failed to get invoices: %s", e)
            raise
        except requests.exceptions.RequestException as e:
            logger.error("Failed to get invoices: %s", e)
            if hasattr(e, 'response') and e.response is not None:
                logger.error("API error: %s", self._extract_api_error_details(e.response))
            raise KSeFQueryError(f"Failed to get invoices: {type(e).__name__}") from e
        except Exception as e:
            logger.error("Unexpected error while getting invoices: %s", e)
            raise KSeFQueryError(f"Unexpected error while getting invoices: {type(e).__name__}") from e
    
    def get_current_sessions(self) -> List[Dict]:
        """
        Get list of current active sessions
        Endpoint: GET /api/v2/auth/sessions/rev2 (GET /auth/sessions is deprecated, sunset 15.06.2027)

        Returns:
            List of active sessions
        """
        if not self.access_token:
            return []

        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/sessions/rev2"
            headers = {
                "Authorization": f"Bearer {self.access_token}"
            }
            
            response = self._request_with_retry("GET", url, headers=headers, timeout=10)
            response.raise_for_status()

            data = response.json()
            sessions = data.get('items', [])
            for session in sessions:
                method_info = session.get("authenticationMethodInfo")
                if method_info:
                    logger.debug("Session auth method: category=%s, code=%s",
                                 self._method_category(method_info), method_info.get("code"))
            return sessions

        except Exception as e:
            logger.warning(f"Failed to get sessions: {e}")
            return []

    TOKEN_STATUS_TIMEOUT = 10

    def get_token_valid_until(self) -> Optional[datetime]:
        """Expiry (validTo, UTC) of the configured KSeF token, or None when unknown.

        Endpoint: GET /v2/tokens/rev2/{referenceNumber} — the reference number is the token's
        first segment; a session logged in with the token may read that token's own status.
        Best effort: token login only, one direct request with the current access token (no
        re-login, no refresh), and None on any problem — 404 before rev2 is live on
        DEMO/PROD (30.12.2026 / 01.01.2027), HTTP or network errors, malformed data. Never
        raises; the token and its reference number are not logged.
        """
        try:
            if self.auth_method != "token" or not self.access_token:
                return None
            if not isinstance(self.token, str) or "|" not in self.token:
                return None
            reference = self.token.split("|", 1)[0]
            if not _TOKEN_REF_RE.fullmatch(reference):
                return None
            url = f"{self.base_url}/{self.API_VERSION}/tokens/rev2/{reference}"
            response = self._request_with_retry(
                "GET", url, headers={"Authorization": f"Bearer {self.access_token}"},
                timeout=self.TOKEN_STATUS_TIMEOUT)
            if response.status_code != 200:
                logger.debug("KSeF token validity unavailable (HTTP %s)", response.status_code)
                return None
            data = response.json()
            valid_to = data.get("validTo") if isinstance(data, dict) else None
            if not isinstance(valid_to, str):
                return None
            parsed = datetime.fromisoformat(valid_to)  # Python >= 3.11: 7-digit fractions, "Z"
            if parsed.tzinfo is None:
                return None
            return parsed.astimezone(timezone.utc)
        except Exception as e:
            # exception text may carry the request URL (with the reference number)
            logger.warning("KSeF token validity check failed (%s)", type(e).__name__)
            return None

    def revoke_current_session(self):
        """
        Revoke the current authentication session
        Endpoint: DELETE /api/v2/auth/sessions/current
        """
        if not self.access_token:
            return

        try:
            url = f"{self.base_url}/{self.API_VERSION}/auth/sessions/current"
            headers = {
                "Authorization": f"Bearer {self.access_token}"
            }

            response = self._request_with_retry("DELETE", url, headers=headers, timeout=10)
            response.raise_for_status()

            logger.info("Session revoked successfully")
        except Exception as e:
            logger.warning(f"Failed to revoke session: {e}")
        finally:
            self.access_token = None
            self.refresh_token = None
            self.session_reference = None
            self.session.close()

    @staticmethod
    def _validate_ksef_number(ksef_number: str) -> bool:
        """
        Validate KSeF number format.
        Expected: NIP(10digits)-YYYYMMDD-RANDOM(6+alnum uppercase)-XX(2 alnum uppercase)
        """
        return bool(_KSEF_NUMBER_PATTERN.match(ksef_number))

    def get_invoice_xml(self, ksef_number: str) -> Optional[Dict]:
        """
        Get invoice XML by KSeF number
        Endpoint: GET /v2/invoices/ksef/{ksefNumber}

        Args:
            ksef_number: KSeF invoice number (e.g., "1234567890-20240101-ABCDEF123456-AB")

        Returns:
            Dict with 'xml_content' (str) and 'sha256_hash' (str), or None if failed
        """
        if not self._validate_ksef_number(ksef_number):
            logger.error(f"Invalid KSeF number format: {ksef_number}")
            return None

        try:
            url = f"{self.base_url}/{self.API_VERSION}/invoices/ksef/{ksef_number}"

            logger.info("Fetching invoice XML for KSeF number: %s", ksef_number)

            response = self._make_authenticated_request("GET", url, timeout=30)
            if response is None:
                logger.error("Cannot get invoice: authentication failed")
                return None

            response.raise_for_status()

            # Get SHA-256 hash from header
            sha256_hash = response.headers.get('x-ms-meta-hash', '')

            # Work on the raw bytes: the hash covers them, and application/xml
            # without a charset makes response.text guess the encoding.
            raw = response.content
            hash_verified = False
            if sha256_hash:
                if not self._verify_sha256(raw, sha256_hash):
                    logger.error("Invoice XML hash mismatch for %s — discarding", ksef_number)
                    return None
                hash_verified = True

            # XML without an encoding declaration is UTF-8; KSeF FA schemas declare UTF-8
            xml_content = raw.decode("utf-8")
            if xml_content.startswith("﻿"):
                xml_content = xml_content[1:]

            logger.info(f"Invoice XML fetched successfully (size: {len(raw)} bytes)")

            return {
                'xml_content': xml_content,
                'sha256_hash': sha256_hash,
                'hash_verified': hash_verified,
                'ksef_number': ksef_number
            }

        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to get invoice XML: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error while getting invoice XML: {e}")
            return None

    # ── UPO (Urzędowe Poświadczenie Odbioru) ────────────────────────────────
    # Pobieranie UPO faktur sprzedażowych. Wymaga tokenu z uprawnieniem
    # Introspection (lub InvoiceWrite, ograniczone do sesji własnych).
    # API zweryfikowane skryptem examples/test_upo_download.py (env=test).

    @staticmethod
    def _verify_sha256(data: bytes, header_b64: str) -> bool:
        """Czy base64(sha256(data)) == wartość z nagłówka x-ms-meta-hash."""
        if not header_b64:
            return False
        actual_b64 = base64.b64encode(hashlib.sha256(data).digest()).decode()
        return actual_b64 == header_b64

    def list_sessions(self, session_type: str = "Online", page_size: int = 50,
                      date_from: Optional[str] = None,
                      date_to: Optional[str] = None) -> List[Dict]:
        """
        List KSeF sessions for the authenticated context.
        Endpoint: GET /v2/sessions (rate: 5/s, 10/min, 60/h)

        Args:
            session_type: "Online" or "Batch"
            page_size: results per page (default 50)
            date_from / date_to: optional ISO datetime range filters

        Returns:
            List of session dicts (empty list on failure).
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/sessions"
            params = {"sessionType": session_type, "pageSize": page_size}
            if date_from:
                params["dateCreatedFrom"] = date_from
            if date_to:
                params["dateCreatedTo"] = date_to

            return self._get_all_pages(url, params, "sessions", "list sessions")

        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to list sessions: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return []

    def get_session_invoices(self, session_reference: str, page_size: int = 100) -> List[Dict]:
        """
        List invoices in a session (includes direct `upoDownloadUrl` SAS links).
        Endpoint: GET /v2/sessions/{referenceNumber}/invoices

        Returns:
            List of invoice dicts (empty list on failure).
        """
        try:
            url = f"{self.base_url}/{self.API_VERSION}/sessions/{session_reference}/invoices"
            params = {"pageSize": page_size}

            return self._get_all_pages(url, params, "invoices", "get session invoices")

        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to get session invoices: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return []

    MAX_CONTINUATION_PAGES = 200

    def _get_all_pages(self, url: str, params: Dict, items_key: str, what: str) -> List[Dict]:
        """GET a list endpoint and follow continuationToken (x-continuation-token)
        until the last page — only the first page was read before, so sessions
        and session invoices beyond it never reached the UPO lookup."""
        items: List[Dict] = []
        token = None
        for _ in range(self.MAX_CONTINUATION_PAGES):
            headers = {"x-continuation-token": token} if token else {}
            response = self._make_authenticated_request(
                "GET", url, params=params, headers=headers, timeout=30
            )
            if response is None:
                logger.error("Cannot %s: authentication failed", what)
                return items
            response.raise_for_status()
            data = response.json()
            items.extend(data.get(items_key, []) or [])
            token = data.get("continuationToken")
            if not token:
                return items
        logger.warning("%s: stopped after %d pages", what, self.MAX_CONTINUATION_PAGES)
        return items

    def get_invoice_upo(self, session_reference: str, ksef_number: str) -> Optional[Dict]:
        """
        Download the UPO (official receipt confirmation) for an invoice.
        Endpoint: GET /v2/sessions/{ref}/invoices/ksef/{ksefNumber}/upo
                  (rate: 10/s, 120/min, 1200/h)

        Verifies the `x-ms-meta-hash` (SHA-256 base64) integrity header. On hash
        mismatch the artifact is discarded (returns None).

        Returns:
            Dict {upo_xml, sha256_hash, hash_verified, ksef_number}, or None on
            failure / hash mismatch. KSeF error 21178 means UPO not yet available.
        """
        if not self._validate_ksef_number(ksef_number):
            logger.error(f"Invalid KSeF number format: {ksef_number}")
            return None

        try:
            url = (f"{self.base_url}/{self.API_VERSION}/sessions/{session_reference}"
                   f"/invoices/ksef/{ksef_number}/upo")

            response = self._make_authenticated_request("GET", url, timeout=60)
            if response is None:
                logger.error("Cannot get UPO: authentication failed")
                return None
            response.raise_for_status()

            content = response.content  # bytes — hash is computed over raw bytes
            header_hash = response.headers.get("x-ms-meta-hash", "")

            if header_hash and not self._verify_sha256(content, header_hash):
                logger.error("UPO SHA-256 mismatch for %s — discarding artifact", ksef_number)
                return None
            if not header_hash:
                logger.warning("UPO for %s has no x-ms-meta-hash header — integrity unverified", ksef_number)

            return {
                "upo_xml": content.decode("utf-8"),
                "sha256_hash": header_hash,
                "hash_verified": bool(header_hash),
                "ksef_number": ksef_number,
            }

        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to get UPO for {ksef_number}: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"API error: {self._extract_api_error_details(e.response)}")
            return None

    def get_api_status(self) -> Dict:
        """Check KSeF API availability without authentication.

        Uses the public /security/public-key-certificates endpoint as a
        connectivity probe — it requires no auth and is available in all
        environments.

        Returns:
            {"available": bool, "environment": str, "url": str,
             "latency_ms": int|None, "error": str|None}
        """
        url = f"{self.base_url}/{self.API_VERSION}/security/public-key-certificates"
        import time as _time
        t0 = _time.monotonic()
        try:
            response = self.session.get(url, timeout=10, verify=True)
            latency_ms = int((_time.monotonic() - t0) * 1000)
            available = response.status_code < 500
            return {
                "available": available,
                "environment": self.environment,
                "url": self.base_url,
                "latency_ms": latency_ms,
                "http_status": response.status_code,
                "error": None if available else f"HTTP {response.status_code}",
            }
        except Exception as e:
            latency_ms = int((_time.monotonic() - t0) * 1000)
            return {
                "available": False,
                "environment": self.environment,
                "url": self.base_url,
                "latency_ms": latency_ms,
                "http_status": None,
                "error": str(e),
            }

