# Changelog

All notable changes to KSeF Monitor are documented here.

## [Unreleased]

### Breaking changes

None — no config change is needed to upgrade.

### Maintenance

- OpenAPI baselines for PROD, DEMO and TEST refreshed to KSeF API 2.11.1 (build
  `2.11.1-*-20261222.1`). No code changes: only the token validity wording ("until the end of the
  Nth day"; the monitor reads `validTo` from the API) and the example token (`internalid-`)
  changed. The MF changelog for 2.11.1 also fixes `POST /invoices/exports`: from 17 December 2026
  until the fix on 22 December, `issueDate` in `_metadata.json` was taken from the `dateType` date
  instead of the invoice issue date (`P_1`). The monitor uses exports only in the manual initial
  load: invoices loaded that way in this period with a date type other than `Issue` (the default is
  `Invoicing`) have a wrong `issue_date`, and loading again does not correct them (existing KSeF
  numbers are skipped).

## [0.6.7] — 2026-12-14

### Breaking changes

None — no config change is needed to upgrade.

### Changed

- **Config error alert (#82):** when `config.json` is readable but fails validation, the monitor
  sends one high-priority "KSeF Monitor failed to start" notification with the error through the
  configured channels before it exits, instead of restarting silently in a loop. The same error is
  repeated after 24 hours; when no channel delivered it, it is retried after 1 hour (state in
  `/data/.config_error_alert.json`); config values are masked in the alert text; sent only
  when the `notifications` section itself is valid. See `docs/NOTIFICATIONS.md` → Troubleshooting.
- **`monitoring` section optional (#82):** a config without it no longer stops the start; all its
  keys have defaults (timezone `Europe/Warsaw`). Previously the section had to exist, even empty.

### Maintenance

- OpenAPI baselines for PROD, DEMO and TEST refreshed to KSeF API 2.11.0 (PROD/DEMO build
  `2.11.0-*-20261210.1`, TEST `2.11.0-te-20261209.1`). No code changes: 2.11.0 adds
  `GET /tokens/limits` and `/internal-ids` operations and a `pattern` for `token` in the
  `POST /tokens/rev2` response — none used by the monitor; in the endpoints the monitor calls only
  examples changed.

## [0.6.6] — 2026-12-07

**First release of the 0.6 line on `main`** (production was on 0.5.6): it contains 0.6.0 – 0.6.5
below plus the changes in this section.

### Upgrade notes (from 0.5.6)

- Back up `data/` (SQLite `invoices.db`) before the upgrade; alembic migrations (phases 1-8) run
  on start.
- `monitoring.date_type` default is now `PermanentStorage` (0.6.5): a config without the key
  switches on upgrade; the first cycle may see known invoices again (deduplicated).
- Deployment from `main` now goes through `.gitea/workflows/ci.yml` (`docker-synology.yml`),
  with the compose file `deploy/synology/compose.yaml` (ports `8888` UI/API and `8999` metrics,
  `./config.json` read-only and `./data` mounted, `restart: unless-stopped`, network
  `10.90.26.0/24`, capabilities limited to CHOWN/DAC_READ_SEARCH/FOWNER/SETUID/SETGID,
  `no-new-privileges`). The deploy script works on `docker-compose.yml` in the deploy directory
  and never overwrites an existing one; a directory with only `compose.yaml` must be switched
  first (Compose v2 prefers `compose.yaml` when both exist). The template now matches the
  production compose (restart policy and pinned network were missing).
- Python 3.11+ outside Docker (3.10 dropped); the image is unchanged at 3.11.
- With token login, generate KSeF tokens with the longest validity (up to 365 days from
  01.01.2027); the monitor warns 14 and 3 days before expiry (see `docs/KSEF_TOKEN.md`).

### Changed

- **KSeF tokens 2027 + auth rev2 (2026-12-07):** the login status poll and the session list use
  `GET /auth/rev2/{referenceNumber}` and `GET /auth/sessions/rev2` (the old revisions are sunset on
  15.06.2027). A failed login now says why: KSeF status code, description and details (control
  characters replaced, token masked, length capped) plus a hint for 450 (token), 460 (certificate),
  415, 425, 470 and 480; the message reaches the cycle error notification and each failed login is
  counted once in `ksef_auth_failures_total` with the KSeF code. With token login the monitor reads the
  token's `validTo` once a day (`GET /tokens/rev2/{referenceNumber}`), exposes
  `ksef_token_valid_until_timestamp_seconds` (NaN when unknown) and sends "KSeF token expires soon"
  14 and 3 days before expiry. Verified on KSeF TEST.
- **Python 3.10 dropped (2026-12-07):** `requires-python >=3.11`, GitHub test matrix 3.11/3.12.
  reportlab 5.1.3 requires pillow>=13 and pillow 13 requires Python 3.11; the last pillow 12.x
  (12.3.0) has open advisories, so keeping 3.10 would mean shipping a vulnerable pillow. The
  Docker image already runs 3.11. The test (3.10) job failed on 2026-12-04 after the bump.
- **Dependencies (2026-12-04):** cryptography 51.0.1, reportlab 5.1.3, prometheus-client 0.26.0,
  pytz 2026.6. `python-dateutil` removed (never imported by the app). `requirements.lock` regenerated;
  reportlab 5.1 requires pillow>=13 (12.3.0 → 13.0.0). Transitive packages with known advisories
  (OSV) upgraded in the lock: aiohttp 3.14.5, certifi 2026.11.20, pypdf 7.2.0, svglib 2.5.0 — OSV
  now reports no known vulnerabilities for the 72 locked packages (pillow 12.3.0, aiohttp 3.14.3,
  pypdf 6.19.0, certifi and svglib 2.2.0 had open ones). Verified on Python 3.11 from the hashed
  lock: full unit suite, MF public-key certificates of TEST/DEMO/PROD parsed and used for RSA-OAEP
  with cryptography 51, and a read-only login on KSeF TEST with both the token and the XAdES
  certificate method (metadata Subject1/Subject2, invoice XML, session revoke).

- OpenAPI baselines for PROD, TEST and DEMO refreshed to KSeF API 2.9.0 (PROD build
  `2.9.0-pr-20261015.1`). No code changes: 2.9.0 adds `ownerPermissions` to
  `POST /permissions/query/personal/grants` (not used by the monitor) and documents error
  code `21001` on 400 responses of most endpoints, including the ones the monitor calls. Per the
  MF API changelog the code was already returned before; the client handles any `exceptionCode`.

### Fixed

- KSeF client requests and responses aligned with OpenAPI 2.10.1 (found by new spec-contract
  tests): `get_current_sessions` read `sessions` instead of `items` from `GET /auth/sessions` and
  always returned an empty list; `list_sessions` sent `dateFrom`/`dateTo` instead of
  `dateCreatedFrom`/`dateCreatedTo` (both unused by current flows); `POST /auth/ksef-token` sent
  `contextIdentifier.type = "nip"` instead of the enum value `"Nip"` (KSeF accepted it; the
  corrected value was verified with a live login on KSeF TEST).

### Maintenance

- **CI install steps hardened** (`check-requirements-updates.yml`, both jobs in `tests.yml`;
  branch `fix/ci-check-requirements-hardening`, commit `1ccc644`, merged straight to `main`, now part of this release).
  Two nightly dependency checks failed for infrastructure reasons: run 2265 (21.10) lost
  `bin/pip` because both matrix jobs ran `pip install --upgrade pip` at the same time in the
  runner tool cache shared between act_runners, and run 2269 (22.10) stopped on a Launchpad
  PPA `503` during `apt-get update`. The pip self-upgrade is gone (the tool cache already
  ships pip 26.2.x), and a failed `apt-get update` is now a warning — `apt-get install`
  still fails the job when packages are unavailable.
- `max-parallel: 1` added to the check-requirements matrix. It takes effect only on
  Gitea ≥ 28 (go-gitea/gitea#36357); Gitea 1.27 ignores it, so concurrent `pip install -r`
  into the shared tool cache is still possible there.

## [0.6.5] — 2026-09-25

### Changed

- **KSeF `dateRange` cap raised from 90 to 100 days.** KSeF API 2.7.1 allows 100 days (UTC) for
  `/invoices/query/metadata` and `/invoices/exports`; PROD serves it since 2026-09-23. The queried
  span is 99 days (same `MAX - 1` margin as before). A one-year initial load now needs 4 export
  windows per subject instead of 5, and a monitor that was offline for up to 100 days catches up
  without skipping invoices.
- **Dependencies:** cryptography 50.0.1, pytz 2026.4, signxml 5.1 (breaking changes in v5 affect
  signature verification only; the app only signs), reportlab 5.0.1 (xhtml2pdf 0.2.20 lifted the
  `<5` requirement). `pyproject.toml` fastapi/starlette ranges aligned with `requirements.txt`
  (starlette was capped `<1.0`, which excluded the PYSEC-2026-161 fix).
- **docker-compose:** the default network is pinned to `10.90.26.0/24` so Docker does not pick a
  192.168.x range that collides with the LAN.
- **Default `monitoring.date_type` is now `PermanentStorage`** (was `Invoicing`). It is the only
  date type KSeF guarantees complete (`permanentStorageHwmDate`), so the polling resumes at the HWM
  and does not miss invoices stored late. Configs that set `date_type` explicitly are unchanged; a
  config without it switches on upgrade — the first cycle may see already-known invoices again,
  they are deduplicated. `initial_load.date_type` keeps its own default (`Invoicing`).

### Fixed (full audit, 2026-09-25)

- **No more lost invoices after a failed check.** A KSeF query error (network, 5xx, auth)
  returned an empty or partial list that the monitor treated as success, the run loop's
  error handler moved `last_check` forward after the cycle had been rolled back, and
  pagination stopped at 10,000 records before following `isTruncated`. The failed subject
  now keeps its `last_check` (other subjects still advance), the query raises instead of
  returning partial data, and truncation is followed past 10,000. In the repeated autumn
  DST hour `last_check` resolves to the earlier instant.
- **Polish characters in invoice PDFs.** With xhtml2pdf 0.2.20 the DejaVu font was refused
  by the default resource policy and PDFs fell back to Helvetica (letters like ą, ł, ź came
  out blank). PDFs are rendered with an explicit policy that allows the font directory.
- **Certificate (XAdES) login** works against KSeF: inclusive C14N for the references and
  ECDSA for EC keys (verified on KSeF TEST with an EC P-256 certificate).
- **Initial load:** a failed DB write or a truncated package without a last date is a
  failed window instead of a silent "success"; the resume cursor follows the queried
  `date_type`; `Issue`/`PermanentStorage` accepted (`IssueDate` kept as an alias); a job
  cancelled before its thread started stays cancelled.
- **Logs:** startup schema migration no longer disables the app's loggers.
- **Login page** loads its stylesheet and icons before signing in.
- **Scheduler:** no extra run right after startup in `daily`/`weekly` mode.
- **Webhook signature** is computed over the exact bytes sent.
- A subject whose query keeps failing no longer stops the artifact/UPO downloads of the
  others; the same error is pushed at most every 6 hours instead of every cycle.
- **iOS push:** a failed registration (Worker down during a reset) is no longer reported as
  registered; it is retried on startup and `POST /push/reset` answers 502.
- `db_admin delete-invoices` works for invoices with artifacts.
- **Colliding file names** (same invoice number and date from different sellers) no longer
  link one invoice to another's PDF/XML — the API served the wrong document. The second
  invoice gets `<name>_<KSeF number>`; the naming pattern is unchanged.
- Polling windows overlap by 15 minutes (KSeF guarantees completeness only below
  `permanentStorageHwmDate`); dedup drops the duplicates.
- The config auto-start of the initial load no longer re-exports the whole history on
  every container start once a job for the same range has finished.
- `python -m app.user_admin` finds the container config (`/config`, `/data`) and
  `/data/invoices.db`.
- Pushover `message_priority: 2` sends the required `retry`/`expire`.
- PEF fallback PDF no longer fails on `<` in names.
- **Multi-part export packages** are decrypted part by part (KSeF encrypts each part
  separately); joining the ciphertexts broke every export split into several parts.
- `date_type: PermanentStorage` resumes from the returned `permanentStorageHwmDate` —
  the point up to which KSeF guarantees a complete result.
- **iOS push reset** takes effect immediately (the notifier kept the old credentials
  until restart).
- Artifact/file-system errors no longer roll back the invoice (which re-notified it every
  cycle); failed artifacts count their retries; a PDF is registered only if written.
- Invoice notifications are logged in the cycle's transaction (the separate SQLite
  connection waited 5 s per channel and dropped the log row).
- UPO: exhausted retries no longer starve later invoices, a stale session map is rebuilt
  before a miss counts, session listings follow `continuationToken`.
- Initial load: a resumed job keeps failures of earlier runs (`completed_with_errors`).
- `GET /api/v1/invoices?subject_type=` works (`Subject1`… in any case; `subject1` returned
  nothing).
- A root-owned `/data` mount is handed to the `ksef` user by the entrypoint.
- A logo in `pdf_templates_dir` is allowed by the PDF resource policy; monitor and API
  render PDFs with the same options.
- A transient DB error at startup no longer regenerates (and unpairs) push credentials.
- **Database upgrades:** databases on alembic revisions of phases 1-3 now reach head (create_all
  used to pre-create tables and the upgrade failed forever); phase 2-4 migrations are idempotent.
- `daily`/`weekly` schedules use `monitoring.timezone` (the container runs in UTC).
- Webhook `method: GET` keeps the nested invoice object (sent as JSON in one parameter) and no
  longer sends an unverifiable signature; a warning explains that GET puts invoice data in URLs.
- UPO forced session-map rebuild is rate-limited to once per hour.
- **Invoice notifications that failed on every channel are retried** (up to 3 attempts, 15 min /
  60 min apart, within 3 days; polling invoices with a logged failure only) instead of being lost.
- Without a database, iOS push credentials are no longer replaced on every second restart.
- `POST /initial-load/start` converts date offsets to UTC and returns 422 (not 500) on mixed input.
- `initial_load.start_date` with a UTC offset in the config no longer stops the automatic start.
- The polling cycle and the XML/PDF/UPO downloads no longer hold the SQLite write lock during network I/O (UI logins and the historical import failed with "database is locked" during KSeF back-off).
- The KSeF token-encryption key is chosen by its validity window and fetched again after a failed login (key rotation without a restart).
- An invoice whose database write fails (e.g. "database is locked") is no longer notified before it is saved; the next cycle notifies it once.
- The polling cycle commits each subject's state before querying the next one (no write lock during the KSeF query).
- A failed migration of push credentials into the database keeps `push_config.json` (devices stayed paired only until the next restart).
- Without a database, deduplication keeps every seen invoice within its TTL instead of the last 1000 (repeated notifications on large batches); the TTL now covers the whole 100-day query window and compares timestamps as dates, not strings.
- An unreadable `push_config.json` (permissions, I/O) stops the push setup instead of being replaced with new credentials.
- Without a database, credentials regenerated from a broken `push_config.json` are saved (a new identity was created on every restart); a file missing only the pairing code keeps its instance and gets a new code.
- Regenerating the pairing code and resetting push credentials report a failure when the result could not be saved; a first start that cannot save new credentials stops the push setup instead of creating a new identity on every restart.
- The XML artifact is committed before PDF rendering (the CIRFMF generator call no longer holds the SQLite write lock).
- `push_config.json` is written atomically (a full disk no longer truncates the credentials); a pairing code or reset saved to JSON because the DB write failed is taken over into the DB on the next start instead of being ignored.
- Initial load stores `form_code` like polling (`schemaVersion`); a negative `Retry-After` no
  longer crashes the 429 handling.
- Invalid `monitoring` values (e.g. string intervals) are rejected at startup instead of
  silently stopping every cycle; previously working values keep their meaning.
- JSON-state mode: a subject with a longer poll interval is polled after upgrading an old
  state file; the error-push throttle resets after a successful cycle.

### Security

- `/ui/setup` requires the **install code** (`api.auth_token` / `/data/api_token.txt`).
- Cookie-authenticated state changes must be same-origin (`Origin`/`Referer`).
- Notification JSON templates escape every field (a buyer identifier typed by the invoice
  issuer could inject JSON keys); `json_number` filter for amounts. `entrypoint.sh` refreshes
  unmodified template copies in `/data` so the fix reaches existing installs; it seeds as
  `ksef` and skips symlinks.
- Slack/Discord/webhook URLs no longer appear in error logs; ios_push `worker_url` must be
  https; plain-http webhook URLs and SMTP login without TLS log a warning.
- CIRFMF PDF generator requests no longer follow redirects (the URL check stays public-only, #64).
- Prometheus labels use route templates / `{id}` — no invoice numbers (seller NIP) on
  `/metrics`, and unauthenticated requests cannot create unbounded series.
- Invoice XML is decoded from raw bytes and checked against `x-ms-meta-hash`; export parts
  are https-only, size-capped, hash-required; `_metadata.json` zip-bomb guard.
- xhtml2pdf resource blocking actually blocks (`''` from `link_callback` kept the URI).
- `api_token.txt` and uploaded certificates are created `0600` with `O_NOFOLLOW`; stale
  login-attempt rows are pruned; KSeF error text is stripped of control characters.
- New `api.forwarded_allow_ips` for a trusted reverse proxy and `api.trusted_origins` for
  the same-origin check behind a proxy that rewrites `Host`.
- 10 failed Bearer attempts per IP in 15 minutes lock Bearer auth for that IP (the global
  rate limit counted each path separately).
- The automatic `admin` account (password = `api.auth_token`) needs a token of 32+ chars
  that passes the password policy; otherwise `/ui/setup` with the token as install code.
- UI shows only known message codes from `?error=`/`?ok=` (no text injection via links);
  paired device names are HTML-escaped on the push page.
- Uncached `/invoices/{n}/xml|pdf` answers 503 instead of blocking in the KSeF limiter.
- `db_admin export-invoices` CSV neutralizes spreadsheet formulas.
- Slack/Discord notifications escape invoice fields: no `<!channel>` pings or disguised
  links from a seller name (`slack_escape`, `discord_escape` template filters).
- Same-origin check requires matching ports when both sides state one.
- The KSeF budget gate also honors an active 429 pause and fails closed on limiter errors.
- Control characters from invoice fields are removed from file names (log injection).
- REST metrics: non-standard HTTP methods share the `OTHER` label.
- HTTP library loggers are capped at WARNING (DEBUG logged webhook URLs and query strings).
- Docker image installs a hash-pinned `requirements.lock` (`--require-hashes`); the
  Synology compose drops all capabilities except CHOWN/DAC_READ_SEARCH/FOWNER/SETUID/SETGID and sets
  `no-new-privileges`. GitHub workflows: external values whitelisted, actions pinned to
  SHAs, image pushed only after the Trivy gate.

### Maintenance

- PROD OpenAPI baseline refreshed to API 2.8.1 (build `2.8.1-pr-20260923.3`).
- KSeF session/token measurement scripts moved to `examples/`; `uv.lock` ignored.
- `build_push_test.yml` removed — it pushed the `test` image to GHCR in parallel with
  `docker-publish.yml`, bypassing its Trivy scan.

## [0.6.4] — 2026-09-23

### Changed

- **Invoice export requests `compressionType: "Zip"` explicitly** (the request field is already in
  the PROD 2.6.1 spec; KSeF API 2.7.1 added `InvoicePackage.compressionType` to the response).
  A package reported as anything other than Zip now fails the export with
  `Unsupported export compression: <type>` instead of a `BadZipFile` deep in decryption.
  Responses without the field (PROD, API 2.6.1) behave as before.

### Fixed

- **Completed export with `package: null` no longer crashes the initial-load job.** The spec marks
  `InvoiceExportStatusResponse.package` as nullable; such a response used to raise in status
  polling and fail the whole job. It now fails only that window with
  `Export completed without package` (it is not treated as an empty, successful import).

### Added

- **`X-System-Warning` is logged** (WARNING, once per distinct value, control characters replaced,
  max 500 chars). Deduplication uses a SHA-256 of the full value, so warnings that differ only
  after the 500-char cut are logged separately. KSeF has sent this header since API 2.6.0; it was
  ignored until now.

### Maintenance

- OpenAPI baselines for TEST and DEMO refreshed to API 2.8.1. PROD baseline unchanged (live PROD
  still serves the 2.6.1 surface as of 2026-09-23).
- Regression test: 403 `problem+json` without `timestamp` (no longer required from API 2.8.x).

## [0.6.3] — 2026-07-31

### Security

- **Runtime image no longer ships `pip`.** The Dockerfile removes `pip` and the `ensurepip`
  wheel bundle after dependencies are installed. pip 26.2 vendors `msgpack 1.1.2` and
  `setuptools 70.3.0` (`pip/_vendor/vendor.txt`), which the Trivy image scan reported as the
  only two HIGH findings (GHSA-6v7p-g79w-8964, CVE-2025-47273) and which failed the
  `docker-publish` workflow. The installed packages themselves were already clean
  (`setuptools 83.0.0`). Verified locally: baseline image 2 HIGH → rebuilt image 0.
  Backported from 0.5.6 on `main`.

  Operator note: `pip install` inside a running container is no longer possible — rebuild
  the image instead.

## [0.6.2] — 2026-07-31

### Added

- **`notifications.webhook.allow_private_network`** (default `false`) — opt-in that lets the
  webhook channel reach an endpoint on a private network (RFC1918 / IPv6 ULA), e.g. a receiver
  on the same LAN or docker bridge. Reported as issue #64. Backported from 0.5.5 on `main`.

  The switch relaxes **only** the private-range check. Loopback, link-local — including the
  cloud metadata address `169.254.169.254`, which reports `is_private == True` in Python's
  `ipaddress` — multicast, reserved and unspecified addresses stay blocked, redirects stay
  disabled, and the CIRFMF PDF-generator URL keeps the strict default. Enabling it logs a
  WARNING at startup. See `docs/SECURITY.md` § SSRF guard.

### Fixed

- A webhook URL rejected by the SSRF guard now logs an **error naming the reason** instead of a
  debug-level "Webhook URL not configured" line.

## [0.6.0] (unreleased) — certificate login, UPO, Lightweight Polling, schema coverage

### Certificate login, UPO, Lightweight Polling, API 2.6.1 (2026-06-28)

**Authentication**
- Certificate login (XAdES-BES, RSA-SHA256) as an alternative to the KSeF token —
  `ksef.auth_method="certificate"` + a `.p12`/`.pfx`; signs `AuthTokenRequest` →
  `POST /auth/xades-signature`. Web UI upload at `/ui/certificate`. Certificate
  validity is checked before auth. See `docs/KSEF_CERTIFICATE_AUTH.md`.
- `publicKeyId` sent in `/auth/ksef-token` for KSeF v2.5.0 public-key rotation.
- `X-Error-Format: problem-details` requested so 400/429 return `problem+json`.

**UPO (Urzędowe Poświadczenie Odbioru)**
- Download UPO for sales invoices (Subject1) in a separate phase
  (`monitoring.fetch_upo`): resolves the session, downloads + SHA-256-verifies
  `/sessions/{ref}/invoices/ksef/{ksef}/upo`, saves `{output_dir}/upo/{ksef}.xml`,
  sets `has_upo`/`upo_path`. Web UI download button + `GET /api/v1/invoices/{ksef}/upo`.

**Lightweight Polling**
- `monitoring.lazy_artifacts` — decouple XML/PDF download from detection (push
  fires from metadata; artifacts fetched in a separate phase, own rate budget).
- `monitoring.subject_poll_intervals` — configurable per-subject polling interval.

**Dependencies / spec**
- OpenAPI specs synced to KSeF 2.6.1 (test/demo/prod).
- cryptography 47→48.0.1 (GHSA-537c-gmf6-5ccf), bcrypt 5.0, pytz 2026.2,
  reportlab 4.5.0; added signxml + lxml (certificate signing).

**Fixes**
- Global API rate limit now enforced under Starlette 1.x — slowapi's default-limit
  middleware no-ops on FastAPI `include_router` routes; enforced explicitly.

### Invoice schema coverage + FA_RR rewrite (2026-06-03)

Full audit of FA(3) v1-0E field coverage against the published XSD, a ground-up
rewrite of the FA_RR parser/template against the real schema, and real XSD files
replacing the previous reference stubs. All schema sources verified against
`crd.gov.pl` (CRD) and `CIRFMF/ksef-docs`.

### Schemas (`spec/`)
- **FA(3) v1-0E** — confirmed current; local copy identical to CRD + CIRFMF
  (`sha256 b646b6b…`). No change.
- **FA(2) v1-0E** — reference stub replaced with the real published XSD
  (namespace `…/2023/06/29/12648/`).
- **FA_RR** — the old `schemat_FA_RR_v1-0E.xsd` stub described a schema that does
  not exist. Replaced with the real **FA_RR(1) v1-1E** XSD
  (`spec/schemat_FA_RR(1)_v1-1E.xsd`, namespace `…/2026/03/06/14189/`).

### FA_RR parser — full rewrite (was non-functional)
- The registered FA_RR namespaces (`…/12978/`, `…/13836/`) do not exist on CRD,
  so real RR invoices never reached `FA_RRInvoiceXMLParser` (they fell through to
  the FA2 path). All FA_RR-specific field names in the old parser were invented
  (`KwotaVatRR`, `StawkaVatRR`, `P_15RR`, `OswiadczenieDostawcy`, …) — none exist
  in the real schema.
- `_FA_RR_NAMESPACES` now includes the real `…/14189/` (old IDs kept only as
  historical aliases). Parser rebuilt around the real structure: `FakturaRR`
  body, `FakturaRRWiersz` line items, fields `P_4A/P_4B/P_4C`, `P_5`, `P_6A-C`,
  `P_7-P_11`, `P_11_1/2`, `P_12_1/2`, `DokumentZaplaty`, `NrKontrahenta`,
  correction (`Podmiot1K/2K`, `NrFaKorygowany`, `NrKSeF/N`). Roles: Podmiot1 =
  nabywca (skupujący/issuer), Podmiot2 = rolnik (dostawca).
- `invoice_pdf_fa_rr.html.j2` rewritten to match (items, totals, payment
  documents, correction, rozliczenie).

### FA(3) — expanded field coverage
Parser (`invoice_xml_parser.py`) now extracts the previously-dropped elements,
rendered in both the xhtml2pdf template and the ReportLab fallback:
- **Corrections:** `Podmiot1K`/`Podmiot2K` (party data before correction),
  `NrFaKorygowany`, `OkresFaKorygowanej`, `NrKSeF`/`NrKSeFN` markers.
- **Markers:** `GV` (VAT group), `JST`, `StatusInfoPodatnika`, `SystemInfo`,
  `BrakID`, `IDWew`, `IDNabywcy`, `AdresKoresp`.
- **Authorized entity:** `PodmiotUpowazniony` (+ `RolaPU`, `EmailPU`, `TelefonPU`).
- **Payment:** `IPKSeF`, `LinkDoPlatnosci`, `RachunekWlasnyBanku`; `WZ`,
  `ZwrotAkcyzy` in header.
- **Transport:** `WysylkaZ`/`WysylkaPrzez`/`WysylkaDo`, `AdresPrzewoznika`.
- **Negations:** `P_19N`, `P_PMarzyN`, `P_22N`.
- **New means of transport:** `P_22B2-B4`, `P_22BT`, `P_22C1`, `P_22D1`,
  `P_NrWierszaNST`.
- **Order lines (advance corrections):** `UU_IDZ`, `P_12Z_XII`, `P_12Z_Zal_15`,
  `GTINZ`, `PKWiUZ`, `CNZ`, `PKOBZ`, `GTUZ`, `ProceduraZ`, `KwotaAkcyzyZ`,
  `StanPrzedZ`.
- **Attachments:** `Zalacznik/Tabela` (column headers, rows, totals).
- Render gap closed: `FP` and `TP` flags now shown in the template.

### Spec drift detection
- `.github/workflows/check_ksef_fa_schema.yml` matrix extended from FA(3)-only to
  also cover **FA(2) v1-0E** and **FA_RR(1) v1-1E** (CRD + CIRFMF cross-check).
  New-version scan now walks both `faktury/schemy/FA` and `faktury/schemy/RR`.

### Tests
- `test_multi_schema_parser.py`: FA_RR tests rewritten against the real schema;
  new `TestFA3ExtendedFields` class covering the added fields. 61 passed.

## [0.5.6] — 2026-07-31

### Security

- **Runtime image no longer ships `pip`.** The Dockerfile removes `pip` and the `ensurepip`
  wheel bundle after dependencies are installed. pip 26.2 vendors `msgpack 1.1.2` and
  `setuptools 70.3.0` (`pip/_vendor/vendor.txt`), which the Trivy image scan reported as the
  only two HIGH findings (GHSA-6v7p-g79w-8964, CVE-2025-47273) and which failed the
  `docker-publish` workflow. The installed packages themselves were already clean
  (`setuptools 83.0.0`). Verified locally: baseline image 2 HIGH → rebuilt image 0.

  Operator note: `pip install` inside a running container is no longer possible — rebuild
  the image instead.

## [0.5.5] — 2026-07-31

### Added

- **`notifications.webhook.allow_private_network`** (default `false`) — opt-in that lets the
  webhook channel reach an endpoint on a private network (RFC1918 / IPv6 ULA), e.g. a receiver
  on the same LAN or docker bridge. Reported as issue #64: the SSRF guard previously disabled
  the channel outright in such setups.

  The switch relaxes **only** the private-range check. Loopback, link-local — including the
  cloud metadata address `169.254.169.254`, which reports `is_private == True` in Python's
  `ipaddress` — multicast, reserved and unspecified addresses stay blocked, redirects stay
  disabled, and the CIRFMF PDF-generator URL keeps the strict default. Enabling it logs a
  WARNING at startup. See `docs/SECURITY.md` § SSRF guard.

### Fixed

- A webhook URL rejected by the SSRF guard now logs an **error naming the reason** instead of a
  debug-level "Webhook URL not configured" line, which made the rejection look like a missing
  configuration.

## [0.5.3] — 2026-05-06 (post-0.5.2 hotfix bundle)

Seven defects surfaced during pre-merge user testing of the 0.5.2 build.
None were caught by the audit cycle — a few were latent bugs from earlier
versions that only became visible once the UI auth path went live.

### Showstoppers

- **Fresh-install lockout (UI):** when `api.enabled=true` and `auth_token`
  was empty, F-01 auto-generated a 48-char random token AND `main.py`
  used that token as the bootstrap admin's password. The operator only
  saw the first 8 chars in WARNING logs (R-01 truncation), so the UI
  was effectively locked: `/ui/login` rejected every guess and
  `/ui/setup` short-circuited because `count_users()==1`.
  `ConfigManager` now sets `api["_auth_token_auto_generated"]` and
  `main.py` skips bootstrap on that marker — the wizard is the only
  sane entry point for a fresh install. Bootstrap still runs when the
  operator supplies `auth_token` themselves (v0.5.0 → v0.5.x upgrade).
- **Initial load: every invoice rejected.** `_map_export_invoice` was
  written against pre-v2.x KSeF field names — `ksefReferenceNumber`,
  `grossValue`, `subjectBy.…`, `invoiceHash.hashSHA.value`. Real
  `_metadata.json` from `/invoices/exports` follows the v2.4
  `InvoiceMetadata` schema (`ksefNumber`, `grossAmount`, `seller.nip`,
  `invoiceHash` as a base64 string). Every lookup returned `None` and
  `db.save_invoice` rejected each row with "Cannot save invoice without
  ksef_number". Re-mapped against the spec example, kept legacy keys as
  fallbacks, also picks up `isSelfInvoicing` / `hasAttachment`.
- **Initial load: KSeF 21405 on every other window.** Both
  `InitialLoadManager` and `InvoiceMonitor._cap_date_from` produced
  91-day windows. KSeF treats `dateRange` as inclusive, max 90 days.
  Fixed via a 89-day `_WINDOW_SPAN` plus a +1-day cursor advance — now
  consecutive windows are non-overlapping and each one is exactly 90
  days inclusive.

### Logging

- **U-12 audit log silently dropped (ALL `logger.info`).**
  `alembic.ini` had `[logger_root] level = WARNING`. `fileConfig()` in
  `alembic/env.py` runs on every boot and clobbered the `INFO` root
  level set by `app.logging_config`. Five of the seven U-12 audit-trail
  events claimed by 0.5.2 — session create / revoke, password change,
  user create, absolute-cap eviction — were therefore invisible in
  production. Bumped alembic root to `INFO`; `[logger_alembic]` and
  `[logger_sqlalchemy]` unchanged.

### GUI

- **Initial load progress stuck at 50% under "Ukończony".**
  `windows_completed` only incremented on a successful export, but the
  job ended in `status=completed` regardless. With the dateRange bug
  above, half the windows failed and the bar never moved past 50%.
  Now bumps the counter on the non-fatal failure path too. Also
  introduces a new `completed_with_errors` job status, an amber
  "Ukończony z błędami" badge, and an inline "Niepowodzenia okien"
  callout populated from `error_message`.
- **Per-window history view (phase 8 migration).** New
  `initial_load_windows` table with FK CASCADE to `initial_load_jobs`
  records every processed window: type, range, status (success/failed),
  imported, skipped, error message, duration. Surfaced via
  `GET /api/v1/initial-load/windows?job_id=…` and a
  "Pokaż historię okien" toggle on the status card — lazy-loaded
  table, no inline event handlers (CSP nonce stays clean).
- **Logo / nav spacing.** The active nav-link's blue background
  visually merged with the "Monitor KSeF" brand text. Added
  `ml-2 sm:ml-4` on the `<nav>` element so only the logo→menu gap
  widens; right-side action spacing is unchanged.

### Documentation

- **iOS App Store status notice.** The published App Store build
  (v1.0.2) predates the push pairing flow. `/ui/push` now shows an
  amber callout under the App Store CTA pointing at
  `kontakt@krzewilabs.pl` for a TestFlight v1.1.x build until that
  release reaches the App Store. Same blockquote added to the iOS Push
  section in `README.md`.

### Migrations

- `h3c4d5e67890` — phase 8: `initial_load_windows`. Idempotent against
  `Base.metadata.create_all`, head-revision check in
  `tests/test_db_migration.py` updated.

### Tests

- `tests/test_security_controls.py`: 2 new in `TestAuthTokenAutoGeneration`
  (`test_auto_gen_sets_marker`, `test_user_token_no_marker`).
- `tests/test_initial_load_manager.py`: 2 new in
  `TestInitialLoadWindowLog` (success+failed roundtrip, error_message
  truncation).
- `tests/test_invoice_monitor.py`: `test_exceeds_range` expectation
  updated (90 days → 89 days) to match the inclusive dateRange semantic.
- Suite: **743 passed, 2 skipped** (was 739).

---

## [0.5.2] — 2026-05-04 (UI auth security audit remediation)

Closes 14 findings from `audit/20260504_security_audit_v0_5_1_ui_auth.md`
(focused review of V5-12/V5-13/V5-14 UI auth surface added in 0.5.1 that
hadn't gone through the v0.5.0 audit cycle). 0 CRITICAL, 0 HIGH originally;
6 MEDIUM, 6 LOW, 5 INFO. All addressed.

### Pre-release fixes (post-audit)

- **Logging:** `alembic.ini` `[logger_root] level` was `WARNING` — the
  `fileConfig()` call in `alembic/env.py` clobbered the `INFO` level set
  by `app.logging_config` at startup, silently dropping every
  `logger.info` after migrations ran. Five of the seven U-12 audit-trail
  events (session create/revoke, password change, user create,
  absolute-cap eviction) were therefore invisible in production. Bumped
  alembic root to `INFO`; `[logger_alembic]` and `[logger_sqlalchemy]`
  unchanged.
- **Fresh-install UX:** when `api.auth_token` is auto-generated (F-01
  fallback), `main.py` no longer bootstraps an `admin` user with that
  random token as the password. The wizard at `/ui/setup` is the only
  sensible entry point for a fresh install — bootstrapping with an
  unknowable password just locked the operator out of the UI. Bootstrap
  still runs when the operator supplies `auth_token` themselves
  (config / env), preserving the v0.5.0 → v0.5.2 upgrade flow. Marker:
  `api["_auth_token_auto_generated"]`.

### Session security

- **U-01** Cookie `Secure` flag now honors `X-Forwarded-Proto` and
  exposes `api.cookie_secure_mode` (`auto` | `always` | `never`). Behind
  a TLS-terminating reverse proxy `request.url.scheme` stays `http`; the
  pre-fix path stripped `Secure` despite the user-facing connection
  being HTTPS.
- **U-04** Opt-in session UA fingerprint binding via
  `api.session_strict_binding`. SHA-256(User-Agent) stored in new
  nullable `ui_sessions.ua_hash` column; mismatch revokes the session
  and bounces to `/ui/login`. Pre-existing rows without `ua_hash` are
  grandfathered (graceful enable on running deployments).
- **U-09** Absolute session lifetime cap of 30 days (`SESSION_ABSOLUTE_LIFETIME`)
  enforced regardless of sliding renewal. Caps the value of a stolen
  cookie even on always-active accounts.
- **U-12** Audit log surface: session create, revoke, absolute-cap eviction,
  failed-login lockout — username_len rather than raw username (U-08
  partial mitigation).

### Authentication strength

- **U-02** SHA-256 + base64 pre-hash for passwords >72 bytes — closes
  bcrypt's silent-truncation collision risk and makes the codebase
  bcrypt-5.0-ready (5.0 raises `ValueError` on >72B otherwise → DoS on
  upgrade for users with long passwords). bcrypt 4.x continues to work.
- **U-03** Per-username brute-force lockout (new `ui_login_attempts`
  table): 5 fails in a 15-minute sliding window → 15-minute lockout.
  `is_login_locked` checked before bcrypt to avoid burning CPU on
  hot-locked accounts and to deny the timing oracle.
- **U-07** Constant-time login: bcrypt always runs (against a
  pre-computed dummy hash when the username does not exist), defeating
  the timing-based username enumeration probe.
- **U-11** Password strength: top-100 breach blocklist (rockyou top-100,
  NIST SP 800-63B guidance, in-process — no corpus dependency) + reject
  passwords containing the username (≥3 chars, case-insensitive).

### Setup wizard hardening

- **U-06** New `create_first_admin_atomic(db, username, password)`
  helper uses `BEGIN IMMEDIATE` to acquire the SQLite RESERVED lock
  eagerly, closing the TOCTOU window between `count_users()` and
  `create_user()` that previously allowed two simultaneous setup POSTs
  to both succeed and create twin admin accounts.

### Web hardening

- **U-05** CSP `script-src` now uses a per-request nonce (16-byte
  `secrets.token_urlsafe`) instead of `'unsafe-inline'`. All inline
  `<script>` tags in `app/ui/templates/*.html` carry
  `nonce="{{ request.state.csp_nonce }}"`. `style-src 'unsafe-inline'`
  remains as a documented carryover (Tailwind utility deltas).
- **U-10** `_safe_next()` strict prefix check: rejects `/ui-attacker/…`
  paths (must be exactly `/ui` or start with `/ui/`).

### Code quality

- **U-13** `count_users()` uses `COUNT(*)` instead of materializing all
  row IDs.
- **U-15** `resolve_ui_session` catches only `(OperationalError,
  DBAPIError)` instead of bare `Exception` — DB hiccups still degrade
  gracefully but genuine programming errors propagate to the 500
  handler instead of being silently swallowed.
- **U-17** Username lookup, lockout keying, and login flow all
  case-insensitive (`func.lower`) — `admin` / `Admin` / `ADMIN` resolve
  to the same row, share the same brute-force counter, and cannot
  exist as separate accounts.

### Migrations

- `f1a2b3c45678` — phase6: `ui_login_attempts`
- `g2b3c4d56789` — phase7: `ui_sessions.ua_hash` (nullable)

### Test count

- `tests/test_ui_user_auth.py`: 91 cases (was 57).
- New classes: `TestUsernameCaseInsensitive` (3), `TestLoginLockout` (7),
  `TestCookieSecureFlag` (6), `TestSessionUaBinding` (6),
  `TestCspNonce` (3); plus extensions to `TestPasswordHashing`,
  `TestSetupWizard`, `TestSessionLifecycle`, `TestValidation`.
- `tests/test_db_migration.py`: head ref bumped to `g2b3c4d56789`.

### Bonus

- `chore: sync spec/openapi.json with KSeF production (2026-04-23 build)` —
  RR enum cleanup, 16-hex validation tightening, build bump
  `20260422.4 → 20260423.2`.
- `ci(deps): respect wontfix label` — `check-requirements-updates.yml`
  no longer auto-reopens issues marked wontfix when the same intentionally
  pinned packages stay outdated; novel packages still create a fresh
  alert (closes recurring noise from issue #28).

---

## [0.5.1] — 2026-04-23 (UI auth UX)

### Browser UI auth — V5-12 + V5-13

V5-01 (audit) closed UI bypass and required Bearer auth for everything. With
no browser-friendly login, users had to paste the API token into a localStorage
modal that re-opened on every dashboard 401 — effectively unusable. V5-12 added
a stop-gap cookie that just stored the token; V5-13 replaces it with proper
user accounts.

**V5-13 — first-launch setup wizard, user/pass, DB-backed sessions**

- New tables (`alembic` revision `e0f1g2h34567`):
  - `ui_users` — id, username (unique), password_hash, created_at, last_login_at
  - `ui_sessions` — id (64-char hex), user_id (FK CASCADE), expires_at, created_at, last_accessed_at
- Password hashing: `bcrypt` (12 rounds), constant-time verify, returns False on corrupted hash
- Sessions: 256-bit opaque IDs (`secrets.token_hex(32)`), 7-day rolling TTL — sliding renewal on each authenticated request
- Routes:
  - `GET/POST /ui/setup` — first-launch wizard, locks once any user exists (idempotent guard, race-safe under concurrent submit)
  - `GET/POST /ui/login` — username + password form
  - `POST /ui/logout` — DELETE from `ui_sessions` + clear cookie
  - `GET /ui/account` — show username; `POST /ui/account/password` — change password (revokes all sessions including current)
- Middleware: cookie validates against DB, falls back to Bearer for curl/integrations; unauthenticated `/ui/*` redirects to `/ui/setup` if 0 users else `/ui/login?next=<path>`
- `/ui/setup`, `/ui/login`, `/ui/logout` exempt from auth (else login flow itself is unreachable)
- Open-redirect guard on `next=` (whitelisted to internal `/ui` paths only — blocks `https://evil/x`, `//evil`)
- Brute-force guard: `slowapi` 5/min on `POST /ui/login` and `POST /ui/account/password`, 3/min on `POST /ui/setup`
- Cookie flags: `HttpOnly`, `SameSite=Strict`, `Secure` when scheme is https, `path=/`, `Max-Age=7d`
- HTML templates: new `setup.html`, `account.html`; `login.html` rewritten with username field; `base.html` shows username in navbar + Logout button when session present
- API auth helper `apiCall` (and `downloadFile`, push reveal) in templates use `credentials: 'same-origin'` so the cookie rides browser fetch — no Bearer needed in JS
- localStorage Bearer modal removed entirely (`getToken`, `saveToken`, `clearToken`, `showTokenModal`, `hideTokenModal`, `TOKEN_KEY`, `#token-modal` block)

**Upgrade path from v0.5.0 — zero key regeneration**

- `api.auth_token` from existing config keeps working as Bearer for curl /
  iOS push pairing / integrations — unchanged
- `main.py` bootstrap: when database is initialized, `auth_token` is set
  (≥ 8 chars), and 0 UI users exist → auto-create user `admin` with
  password = the configured `auth_token`. Logs a warning instructing
  the operator to log in and change the password via `/ui/account`.
- Net effect: pull `v0.5.1` image, restart container → log in to UI as
  `admin` / `<your existing token>` → all old API/Bearer flows still work
- For fresh installs (no `auth_token` in config) → `/ui/setup` wizard runs
  on first browser visit (V5-13 default flow)

**V5-12 — interim cookie session (superseded by V5-13)**

- Replaced localStorage Bearer with HttpOnly cookie. Cookie value was the API
  token itself (no DB users yet). Removed in V5-13 — superseded by opaque
  session IDs tied to user rows.

**CLI — `app.user_admin`**

- `python -m app.user_admin list` — list users
- `python -m app.user_admin add <username>` — create user (prompts for password twice)
- `python -m app.user_admin reset-password <username>` — reset (revokes all sessions)
- `python -m app.user_admin delete <username>` — delete (refuses last user; would lock UI to setup wizard, intentional)
- `python -m app.user_admin cleanup-sessions` — purge expired

**Dependencies**

- `bcrypt>=4.2.0,<5.0.0` added to `requirements.txt`

**Tests**

- New `tests/test_ui_user_auth.py`: 49 tests covering hashing, validation, user CRUD, session lifecycle (create/validate/expire/cleanup/sliding renewal), setup wizard (form/POST/lock-after-first-user/race), login flow (success/wrong-password/unknown-user/no-users-bounce/open-redirect/protocol-relative), session auth (cookie grants UI+API, Bearer parity, invalid cookie redirect), logout (DB revocation + cookie clear), account password change (current-required, mismatch-rejected, success-revokes-sessions, unauthenticated-redirect)
- `tests/test_api_auth.py` updated: replaced V5-12 cookie-equals-token tests with `TestUiAuthEndpointsExempt` (login/setup/logout never 401); existing `TestUiAuth` updated for redirect-to-login flow (401→303)
- `tests/test_db_migration.py` head revision bumped from `d9e0f1g2h345` to `e0f1g2h34567`
- 85 of the 85 V5-13 + V5-12 + adjacent tests pass

### Fixes on top of V5-13 (same 0.5.1)

**V5-14 — `/ui/account` broken when auth_token empty or `ui_public=true`**

- Bug: session state (`request.state.ui_user_id` / `ui_username`) was only
  populated inside the auth middleware. That middleware was either skipped
  (`auth_token` empty, dev mode) or short-circuited (`ui_public=true`,
  reverse-proxy mode) → navbar showed no account/logout links, and
  `/ui/account` redirected to `/ui/login` in a loop.
- Fix: split into two middleware layers.
  - `resolve_ui_session` — always runs (registered last → outermost in
    Starlette). Reads `mksef_session` cookie, calls `validate_session`,
    populates `request.state` for downstream handlers.
  - `verify_auth` — only registered when `auth_token` is set. Now a
    pure gate: accept if `ui_user_id` already set by resolver, else Bearer,
    else redirect/401. No longer owns cookie validation.
- Templates: Jinja `{% if ui_username %}` now evaluates truthy under every
  config permutation → navbar account + logout always render for logged-in
  users, `/ui/account` form renders instead of redirecting.
- Regression tests: 4 new in `tests/test_ui_user_auth.py::TestSessionResolver`
  covering `ui_public=true` + account, navbar visibility with ui_public,
  no-auth-token + account, password change revoke under ui_public.

**V5-15 — Dark theme + iOS app visual alignment**

- Palette aligned with iOS `Assets.xcassets` dark appearance values:
  `--app-bg: #0B1A3E` (deep navy), `--card-bg: #1A2B50`, `--accent: #007AFF`
  (Apple blue), status colors from iOS system (green `#34C759`, orange
  `#FF9500`, red `#FF3B30`).
- Dark-only; `<meta name="color-scheme" content="dark">`. Tailwind base
  utilities overridden with `!important` in a single `<style>` block so
  prebuilt `tailwind.min.css` doesn't need to regenerate.
- iOS app icon reused: `app/ui/static/icon-64.png` (navbar), `icon-128.png`
  (apple-touch-icon), `favicon.png` (32x32). Source:
  `monitor_ksef_ios/.../AppIcon.appiconset/icon_dark_1024.png`, resized
  with `sips`. Inline SVG logos in `base.html`, `login.html`, `setup.html`
  replaced with `<img>` tags.
- Footer version string reads `{{ ui_version }}` (was hard-coded `v0.5`).

**V5-16 — `POST /api/v1/monitor/trigger` returned "Trigger failed"**

- Bug: router called `monitor.scheduler.force_next_run()` — a phantom API.
  `Scheduler` exposes `should_run()` / `wait_until_next_run()`, not
  `force_next_run`. Every UI "Sprawdź" click raised `AttributeError` →
  caught and returned `{"triggered": false, "message": "Trigger failed"}`.
- Fix: call `monitor.trigger_check()` (already exists in `InvoiceMonitor`,
  flips `_manual_trigger = True` — same path used by the `SIGUSR1` CLI
  signal). Removes the scheduler-existence check.
- Tests: `tests/test_api_monitor.py::TestTriggerEndpoint` asserts
  `monitor.trigger_check.assert_called_once()`; `tests/test_api_rate_limit.py`
  `_make_app` mock updated likewise.

**V5-17 — PDF footer stamped `KSeF Monitor v0.3` on every invoice**

- Bug: both PDF renderers had the version hard-coded as `v0.3`, never
  updated since the 0.3 release. Every invoice generated — by ReportLab
  fallback or xhtml2pdf primary — carried the stale stamp.
- Fix: single source of truth via `app.__version__`.
  - `app/invoice_pdf_generator.py:1002` (ReportLab): f-string reads
    `_APP_VERSION`.
  - `app/invoice_pdf_template.py:304`: adds `app_version` to Jinja context.
  - `app/templates/invoice_pdf.html.j2:817`: footer uses `{{ app_version }}`.
- On test branch the footer now reads `v0.5.1`. After merge to main, it
  will follow whatever `app/__init__.py` declares.

### Known follow-ups (non-blocking)

- Multi-user admin panel (add/delete other users from UI) — currently CLI-only
- Optional 2FA / TOTP for `/ui/login`
- Session list in account page (revoke individual devices)
- Rotate cookie value on each request (defense in depth against session-fixation if cookie ever leaked over a misconfigured proxy)
- Light-mode toggle (currently dark-only to match iOS default theme)

---

## [0.5.0] — 2026-04 (security-hardened)

### Security — fixes from audit `20260421_security_audit_docker_v0_5_test_branch.md`

**P1 — HIGH severity closures**

- **V5-01** narrow API auth whitelist from pattern-match (`/ui/**`, `/api/v1/invoices/**/pdf|xml`, `/api/v1/push/devices`, `/api/v1/monitor/ksef-status`) to exact-match `{/docs, /redoc, /openapi.json, /api/v1/monitor/health}`. `api.ui_public=true` config opt-in re-enables `/ui` bypass for legacy reverse-proxy deployments.
- **V5-02** mask `pairing_code` in unauthenticated `/ui/push` and `/api/v1/push/setup` — now shows `X…Y` preview only. Plaintext code + QR moved behind auth-gated `GET /api/v1/push/pairing`. Pairing code widened from 32-bit → 64-bit (`secrets.token_hex(8)`).
- **V5-03** `/api/v1/invoices/{ksef}/pdf|xml` auth bypass removed; `ksef_number` validated via Pydantic `KsefNumberPath` regex at path-param layer (422 on mismatch); `Content-Disposition` filename uses `urllib.parse.quote()`.
- **V5-04** supply chain pinning:
  - `urllib3>=2.6.0,<3.0.0` (closes CVE-2025-66418 CVSS 8.9, CVE-2025-66471)
  - `starlette>=0.49.1,<1.0.0` (closes CVE-2025-62727; caps below 1.0 for Python 3.9 compat)
  - `python-multipart>=0.0.22,<1.0.0` (closes CVE-2024-53981, CVE-2026-40347, CVE-2026-24486)
  - `cryptography==46.0.7` unified across `pyproject.toml` and `requirements.txt` (closes CVE-2026-39892)
  - New `requirements.lock` built with `pip-compile --generate-hashes`; Dockerfile installs via `pip install --require-hashes`.
  - CI adds `pip-audit --strict` against lockfile and `trivy image` scan of the built container (exit-code 1 on CRITICAL/HIGH).
  - **Known follow-up:** lockfile was compiled under Python 3.12 in the dev sandbox; regenerate under Python 3.11 (matching Dockerfile base) before tagging release.

**P2 — MEDIUM severity closures**

- **V5-05** security headers expanded: `Content-Security-Policy` (default-src 'self', frame-ancestors 'none'), `Strict-Transport-Security`, `Referrer-Policy`, `Permissions-Policy`.
- **V5-06** per-endpoint `slowapi` rate limits on all mutating routes and invoice downloads: `/monitor/trigger` 2/min, `/initial-load/start` 1/hr, `/push/regenerate` 5/hr, `/push/reset` 1/hr, `/invoices/{}/pdf|xml` 30/min. All limits overridable in `api.rate_limit` config.
- **V5-07** shared SSRF guard `app._ssrf_guard.is_safe_public_url` applied to webhook notifier (existing) and CIRFMF PDF generator URL (new — rejects private/loopback/link-local/multicast/reserved IPs).
- **V5-08** `xhtml2pdf.pisa.CreatePDF` passes `link_callback` that allows only `data:` URIs and bundled template paths — blocks SSRF/LFI through user-customized PDF templates.
- **V5-09 / V5-12** version string unified to `0.5.0`, single-source via `app.__version__` (was split across `"2.0.0"`, `"0.4.0"`, and literal strings).

**P2 — hardening**

- **V5-10** Tailwind CSS self-hosted (`app/ui/static/tailwind.min.css`, built from scanned templates — 15 KB vs. 3 MB CDN snapshot). CDN dependency removed from `base.html`. Cache-busting via `?v={version}` query string. Build reproducibility: `app/ui/tailwind.config.js`, `tailwind.input.css`, `README.md` with regen command.

**P3 — backlog / defense in depth**

- **V5-11** initial-load job `StartJobRequest` rejects date ranges > 5 years (1826 days) via Pydantic `model_validator`.
- **v0.4 F-06** Jinja2 autoescape extension-driven — `_jinja_autoescape(name)` callable enables autoescape for `.html*`, `.json.j2`, `.xml*`. Shipped JSON templates wrapped in `{% autoescape false %}` to preserve explicit `|json_escape` behavior; user-customized `.json.j2` templates that omit the filter now get HTML-style escaping as a safety net.
- **v0.4 F-07** `_migrate_schema` runtime `ALTER TABLE` f-string loop replaced by `alembic.command.upgrade(head)` / `stamp(head)` detection based on `alembic_version` table presence. Warning logged when stamping a non-pristine DB (operator should run `alembic stamp <rev>; alembic upgrade head` manually for v0.4 → v0.5 column-level migrations).
- **v0.4 F-09** `entrypoint.sh` rootless mode: when `id -u` ≠ 0, skip `usermod`/`groupmod`/`chown` dance, do best-effort template seeding, `exec python main.py` directly (supports Podman rootless, userns-remap, rootless Docker).

### Known follow-ups (non-blocking)

1. **Regenerate `requirements.lock` under Python 3.11** — current lockfile was built with Python 3.12. Plan specified 3.11 to match Dockerfile base. Depends on Docker Desktop availability in the build environment.
2. **Tighten CSP `script-src 'unsafe-inline'`** — move `push.html` reveal JS to `app/ui/static/push.js` and switch CSP to hashed/nonce-based script allowlist.
3. **Unify slowapi limiter module location** — `app/api/_limiter.py` sibling-to-API works, but `app/_limiter.py` (beside `_ssrf_guard.py`) would be more consistent.

### Test results

`pytest tests/` reports **626 passed / 2 skipped / 15 pre-existing failures** (Prometheus + timezone tests unrelated to audit). All new tests for V5-01…V5-11 pass (+13 net new tests).

---

## [0.4.0] — 2026-02

_See git history for the v0.4 baseline. The v0.4 → v0.5 security delta is documented above._
