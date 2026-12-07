# Tokeny KSeF 2027 + auth rev2 — plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** czytelne błędy logowania KSeF, migracja statusu uwierzytelnienia i listy sesji na rev2, ostrzeżenie przed wygaśnięciem tokenu KSeF.

**Architecture:** zmiany w `KSeFClient` (status auth rev2 + opis błędu, odczyt `validTo` własnego tokenu), nowy Gauge w `PrometheusMetrics`, dobowy krok w `InvoiceMonitor._check_and_drain`. Bez nowych zależności i plików aplikacji.

**Tech Stack:** Python >=3.11 (3.10 porzucony 2026-12-07, `fb5fad9`; obraz Docker 3.11, matrix CI GitHub 3.11/3.12), requests, prometheus-client, pytest (+ `tests/spec_contract.py`).

**Spec:** `docs/superpowers/specs/2026-12-04-ksef-tokens-2027-auth-rev2-design.md`

## Global Constraints

- Gałąź robocza od `origin/test`; repo `ksef_monitor_v0_1`; commit dopiero za zgodą usera.
- Testy pisze inny model niż implementujący, przed kodem; mocki KSeF walidowane `assert_matches(<schema>, body)` z `tests/spec_contract.py` względem `spec/openapi.json`.
- Komunikaty, logi i nazwy w kodzie po angielsku (styl pliku). Token KSeF i jego numer referencyjny nigdy w logach ani komunikatach.
- Odczyt ważności tokenu nigdy nie rzuca wyjątku do cyklu i nigdy nie wywołuje `send_error_notification`.
- Endpointy: `GET /auth/rev2/{referenceNumber}` (schema `AuthenticationOperationStatusResponseRev2`), `GET /auth/sessions/rev2` (`AuthenticationListResponseRev2`), `GET /tokens/rev2/{referenceNumber}` (`TokenStatusResponseRev2`, `spec/openapi-test.json`).
- Tekst z KSeF (`description`, `details`) to dane z zewnątrz: znaki niedrukowalne → spacja (jak `_extract_api_error_details`), limit 500 znaków, token i jego numer referencyjny zamaskowane, zanim trafią do `last_auth_error`, logu, wyjątku lub powiadomienia.
- Jedno nieudane logowanie = dokładnie jedno `on_auth_failure(...)` z kodem KSeF (np. 450); `_handle_401_refresh` nie dolicza drugiego (401), gdy `authenticate()` już zgłosiło.
- Progi ostrzeżeń: 14 dni (priorytet 0) i 3 dni (priorytet 1). Odczyt najwyżej raz na 86400 s.
- Format numeru referencyjnego tokenu: `^\d{8}-[A-Z]{2}-[0-9A-F]{10}-[0-9A-F]{10}-[0-9A-F]{2}$` (pierwszy segment tokenu przed `|`).

## Review Focus

1. `validTo` z 7 cyframi ułamka sekundy i offsetem (`2026-02-05T11:30:53.2815669+00:00`, tak zwraca KSeF TEST) albo z `Z` — `datetime.fromisoformat` na Pythonie ≥3.11 parsuje oba (sprawdzone 2026-12-04); bez własnej normalizacji, test pilnuje formatów → test w Task 2.
2. Token bez `|` albo z pierwszym segmentem o innym kształcie (stary format, literówka w configu) → brak zapytania HTTP, `None`, bez wyjątku → test w Task 2.
3. KSeF zwraca status 450 z `details` zawierającym tekst MF (polskie znaki) → komunikat zawiera kod, opis i szczegół, bez tokenu → test w Task 1.
4. Restart procesu w oknie 14 dni → ostrzeżenie wysłane ponownie raz (świadoma decyzja ze spec; pamięć procesu) — test, że w jednym procesie drugi raz nie idzie → Task 3.
5. `validTo` już w przeszłości → bez ostrzeżenia „wygasa” (logowanie i tak zwróci 450 z czytelnym błędem z Task 1) → test w Task 3.

---

### Task 1: Status uwierzytelnienia rev2 + czytelne błędy logowania + sesje rev2

**Files:**
- Modify: `app/ksef_client.py` — `_wait_for_auth_status` (~l. 672–728), `authenticate` / `_authenticate_certificate_flow` (wywołania `on_auth_failure(0)`, ~l. 427, 473), `get_invoices_metadata` (`KSeFQueryError`, ~l. 828), `get_current_sessions` (~l. 960)
- Test: `tests/test_ksef_client.py` (nowa klasa `TestAuthStatusRev2`)

**Interfaces:**
- Produces: `describe_auth_status(code: int, description: str, details: list[str] | None) -> str` (funkcja modułowa w `app/ksef_client.py`); atrybut `KSeFClient.last_auth_error: Optional[str]` (None po udanym logowaniu); `on_auth_failure(<kod statusu KSeF>)` zamiast `0`, gdy kod znany.

- [ ] **Step 1: Testy (inny model)**
  - `test_status_poll_uses_rev2_endpoint` — URL kończy się `/v2/auth/rev2/{ref}`; odpowiedź 200 `status.code=200`, `authenticationMethodInfo.category` jako obiekt `{code, rawCode, displayName}` → `_wait_for_auth_status` zwraca True, `last_auth_error is None`.
  - `test_status_450_expired_token_is_described` — `status = {code: 450, description: "Uwierzytelnianie zakończone niepowodzeniem z powodu błędnego tokenu", details: ["Token poza okresem ważności"]}` → zwraca False; `last_auth_error` zawiera `"450"`, `"Token poza okresem ważności"` oraz wskazówkę z `"new KSeF token"`; nie zawiera tokenu z configu; `on_auth_failure` wywołane z `450`.
  - `test_status_460_certificate_hint`, `test_status_415_permissions_hint`, `test_status_unknown_code_uses_description` (np. 499 → opis z KSeF w komunikacie).
  - `test_auth_failure_counted_once` — 401 na zapytaniu → refresh nieudany → `authenticate()` kończy się 450 → `on_auth_failure` wywołane dokładnie raz, z `450`.
  - `test_status_details_sanitized` — `details` ze znakami `\n`, `\x1b` i tokenem z configu w treści oraz 2000 znaków → `last_auth_error` bez znaków sterujących, bez tokenu, ≤ 600 znaków.
  - `test_query_error_carries_auth_reason` — `get_invoices_metadata` przy nieudanym logowaniu z 450 rzuca `KSeFQueryError`, którego `str()` zawiera `"Token poza okresem ważności"`.
  - `test_current_sessions_use_rev2_items` — URL `/v2/auth/sessions/rev2`, odpowiedź `{"items": [...]}` zgodna ze spec → zwraca listę.
  - Każda odpowiedź mock przechodzi `assert_matches` dla schematu rev2.
- [ ] **Step 2:** `pytest tests/test_ksef_client.py -k Rev2 -q` → FAIL (stary URL / brak `describe_auth_status`).
- [ ] **Step 3: Implementacja** — `describe_auth_status`: mapa podpowiedzi 450 token / 460 certyfikat / 415 uprawnienia / 425 unieważnione / 470, 480 zablokowane (kontakt z MF); format `"KSeF authentication failed ({code}: {description}; {details joined}) — {hint}"`, bez podpowiedzi dla nieznanego kodu. `_wait_for_auth_status` → URL rev2, zapis `last_auth_error`, log `category.get("code")` gdy `category` jest dict. `get_current_sessions` → `/auth/sessions/rev2`.
- [ ] **Step 4:** cały `tests/test_ksef_client.py` + `tests/test_certificate_auth.py` → PASS.

### Task 2: Odczyt ważności własnego tokenu + metryka

**Files:**
- Modify: `app/ksef_client.py` (nowa metoda), `app/prometheus_metrics.py` (nowy Gauge + setter)
- Test: `tests/test_ksef_client.py` (`TestTokenValidity`), `tests/test_logging_config.py` (Gauge w realnym rejestrze)

**Interfaces:**
- Consumes: `_make_authenticated_request` (istniejąca).
- Produces: `KSeFClient.get_token_valid_until() -> Optional[datetime]` (aware UTC; `None` gdy `auth_method != "token"`, brak `access_token`, zły format tokenu, 401/404, błąd HTTP/sieci/parsowania — nigdy wyjątek). Jedno bezpośrednie zapytanie `self._request_with_retry("GET", ..., timeout=10)` z nagłówkiem Bearer — **bez** `_make_authenticated_request` i bez ponownego logowania. `PrometheusMetrics.set_token_valid_until(valid_until: Optional[datetime]) -> None` (Gauge `ksef_token_valid_until_timestamp`, `unit='seconds'`; `None` → `NaN`, żeby nie zostawiać nieaktualnej wartości).

- [ ] **Step 1: Testy (inny model)**
  - `test_valid_until_from_rev2_status` — 200 z `TokenStatusResponseRev2` (walidowane względem `spec/openapi-test.json`), `validTo = "2027-11-30T23:00:00+00:00"` → `datetime(2027, 11, 30, 23, 0, tzinfo=timezone.utc)`; URL `/v2/tokens/rev2/<pierwszy segment tokenu>`.
  - `test_valid_until_seven_digit_fraction` — `validTo = "2027-02-05T11:30:53.2815669+00:00"` → poprawny datetime (Review Focus 1).
  - `test_valid_until_no_access_token_no_request` — `access_token = None` → `None`, zero zapytań, `authenticate` nie wołane.
  - `test_valid_until_404_returns_none`, `test_valid_until_network_error_returns_none`, `test_valid_until_certificate_auth_returns_none_without_request`, `test_valid_until_malformed_token_no_request` (token `"abc"` i `"x|y|z"`) (Review Focus 2).
  - `test_valid_until_does_not_log_token_reference` — `caplog` nie zawiera pierwszego segmentu tokenu.
  - `TestPrometheusMetricsRealRegistry::test_token_valid_until_gauge` — `set_token_valid_until(...)` → `ksef_token_valid_until_timestamp_seconds` = unix time; `set_token_valid_until(None)` → `NaN`.
- [ ] **Step 2:** testy → FAIL.
- [ ] **Step 3: Implementacja** — walidacja segmentu `re.fullmatch` regexem z Global Constraints przed zbudowaniem URL; parsowanie `datetime.fromisoformat` (Python ≥3.11), wynik bez strefy → odrzucony (`None`).
- [ ] **Step 4:** testy → PASS.

### Task 3: Dobowe ostrzeżenie w InvoiceMonitor

**Files:**
- Modify: `app/invoice_monitor.py` — `_check_and_drain` (~l. 1505) + nowa metoda
- Test: `tests/test_invoice_monitor.py` (`TestTokenExpiryWarning`)

**Interfaces:**
- Consumes: `KSeFClient.get_token_valid_until()`, `PrometheusMetrics.set_token_valid_until()`, `notifier.send_notification(title, message, priority)`.
- Produces: `InvoiceMonitor._check_token_expiry(now: Optional[datetime] = None) -> None`; stałe `TOKEN_EXPIRY_CHECK_SECONDS = 86400`, `TOKEN_EXPIRY_WARN_DAYS = (14, 3)`.

- [ ] **Step 1: Testy (inny model)** — `now` wstrzykiwany, monotoniczny zegar patchowany:
  - 20 dni do `validTo` → brak powiadomienia, Gauge ustawiony.
  - 10 dni → jedno `send_notification` z priorytetem 0; tytuł `"KSeF token expires soon"`; treść zawiera datę `YYYY-MM-DD` i liczbę dni, bez tokenu.
  - Drugie wywołanie < 24 h → brak zapytania (`get_token_valid_until` nie wołane).
  - Po 24 h przy 2 dniach → powiadomienie z priorytetem 1; kolejne po 24 h przy 1 dniu → brak (próg 3 już wysłany).
  - `validTo` w przeszłości → brak powiadomienia (Review Focus 5).
  - `get_token_valid_until` zwraca `None` / rzuca wyjątek → Gauge ustawiony na brak danych (`set_token_valid_until(None)`), brak powiadomień, `send_error_notification` nie wołane, `_check_and_drain` kończy się normalnie.
  - `_check_and_drain` woła `_check_token_expiry` także gdy `check_for_new_invoices` rzuci `KSeFQueryError` (wyjątek nadal propagowany po kroku).
- [ ] **Step 2:** testy → FAIL. **Step 3:** implementacja. **Step 4:** testy → PASS.

### Task 4: Dokumentacja + weryfikacja na żywo

**Files:** vault (najpierw) → repo: `docs/CONFIGURATION.md`, `docs/KSEF_TOKEN.md`, `docs/ROADMAP.md`, `docs/TODO.md` (odhaczenie pozycji z 30.11), `CHANGELOG.md`.

- [ ] Opis: generowanie tokenu z ważnością do 365 dni; ostrzeżenia 14/3 dni (po restarcie procesu ostrzeżenie dla tego samego progu może przyjść ponownie — pamięć procesu); metryka `ksef_token_valid_until_timestamp_seconds`; nowe komunikaty błędów logowania.
- [ ] Pełny suite (Python 3.11 z locka) → 0 failed.
- [ ] Na żywo, KSeF TEST: logowanie tokenem i certyfikatem (status przez rev2), `get_token_valid_until()` zwraca `2027-11-30T23:00Z` dla tokenu z `config_test.json`; unieważnienie sesji.
- [ ] Runda bridge'ów (codex + cloud + ollama) na diff; poprawki; commit/push na `test` dopiero za zgodą usera.
