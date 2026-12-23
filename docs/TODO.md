# TODO — KSeF Monitor (Docker)

Stan na: 2026-12-23 — `main` = 0.6.7 (`80916c7`, PROD); `test` = 0.6.7 + ci-templates v0.26.0 (`3c3da03`) + baseline'y OpenAPI 2.11.1.

- [ ] (user, NAS) KSeF 2.11.1 poprawił `POST /invoices/exports`: od 17.12 do wdrożenia poprawki 22.12 `issueDate` w `_metadata.json` szedł z daty `dateType` zamiast `P_1`. Sprawdzić na PROD i TEST, czy pierwsze ładowanie (jedyne użycie eksportu) szło w tym okresie: `docker exec ksef-monitor python3 -c "import json,sqlite3; p=json.load(open('/data/config.json')).get('database',{}).get('path','/data/invoices.db'); c=sqlite3.connect(p); print(c.execute(\"select date_type, count(*), min(created_at), max(created_at) from initial_load_jobs where created_at >= '2026-12-17' group by date_type\").fetchall()); print(c.execute(\"select count(*) from invoices where source='initial_load' and created_at >= '2026-12-17'\").fetchone())"` (zapytania sprawdzone na schemacie aplikacji) — `[]` i `(0,)` = brak wpływu; zadania z `date_type` `Issue` też bez wpływu. Inaczej (domyślny `Invoicing` i pozostałe) faktury z tego ładowania mają zły `issue_date` w kolumnie i w `raw_metadata` (filtry, sortowanie, statystyki po dacie wystawienia), a ponowne ładowanie ich nie poprawi, bo import pomija istniejące `ksef_number` — poprawka danych do ustalenia po wyniku
Sekcje 0.5.x poniżej zostają jako historia; scenariusze user-testu nadal obowiązują dla merge `test` → `main`.

### Release 0.6.7 → `test` + `main` (gałąź `release/0.6.7`, 2026-12-14)

`main` (0.6.6, `737ee7f`) nie ma commitów spoza `test` — wydanie na `main` = fast-forward do `test`, bez konfliktów.
Zakres: alert o błędzie konfiguracji + opcjonalna sekcja `monitoring` (#82), baseline'y OpenAPI 2.11.0 (PROD/DEMO/TEST).
Bez zmian w configu, compose i zależnościach. Notatki do wydania: `docs/releases/v0.6.7.md`.

- [x] Wersja 0.6.7 (`app/__init__.py`, `pyproject.toml`, README), CHANGELOG `[0.6.7] — 2026-12-14`, notatki do wydania
- [x] (2026-12-14) Push `test` (`80916c7`) → Gitea CI run 2625 success, health TEST `{"status":"ok","version":"0.6.7","db_connected":true}`; gałąź `release/0.6.7` usunięta (tylko lokalna)
- [ ] (opcjonalnie, user) sprawdzenie alertu #82 na TEST: zepsuty `config.json` → jedno powiadomienie „KSeF Monitor failed to start”, potem przywrócić config
- [x] (2026-12-14, zgoda usera) Wydanie na `main`: fast-forward `737ee7f..80916c7`, push → Gitea run 2626 success, health PROD `{"status":"ok","version":"0.6.7","db_connected":true}`, `ksef_monitor_up 1`, pierwszy cykl zaraz po starcie. Bez kroków na NAS (compose/CI/zależności bez zmian). Wycofanie: obraz 0.6.6 = revert na `main` (kolejny push = deploy), tylko za zgodą
- [x] (2026-12-14) Tag `v0.6.7` (annotated, `80916c7`) na Gitei; mirror GitHub ma tag (`POST push_mirrors-sync` dał 422, ale tag i `main` już były zsynchronizowane); release https://github.com/mlotocki2k/KSeF_Monitor/releases/tag/v0.6.7 („Latest”), treść z `docs/releases/v0.6.7.md` (link do CHANGELOG absolutny). GitHub `main`: Unit Tests, CodeQL, docker-publish `main` i `v0.6.7` success

### Release 0.6.6 → `main` (gałąź `release/0.6.6`) — zastępuje `release/0.6.5`

Gałąź = `origin/test` + merge `origin/main` (konflikty jak w 0.6.5: wersje, requirements, SSRF guard na korzyść `test`;
CHANGELOG z wpisami 0.5.5/0.5.6 z `main`; `.github/workflows` scalone — Gitea-kompatybilne listowanie issue z `main` +
deduplikacja komentarzy i matrix 3.11/3.12 z `test`). Suite: 1213 passed. Notatki do wydania: `docs/releases/v0.6.6.md`.

**Merge na `main` = automatyczny deploy PROD** (`.gitea/workflows/ci.yml` → `docker-synology.yml@v0.26.0`, obraz `:latest`,
`docker.krzewiny.net`, compose z `deploy/synology/compose.yaml`) — pierwszy prodowy deploy tą ścieżką; od tej chwili Gitea
nie odpala `.github/workflows` na `main` (boty spec/deps tylko na GitHubie).

Kroki ręczne na NAS (user, sesja DSM/SSH — nie agent):
- [x] Kopia compose: `compose_pre_066.yml` (2026-12-07). Stan PROD: `compose.yaml`, obraz `ghcr.io/mlotocki2k/ksef_monitor:latest`, porty/bindy zgodne z `deploy/synology/compose.yaml`
- [x] (zapisany niżej) Digest obecnego obrazu (do wycofania — `:latest` w GHCR po merge na `main` też stanie się 0.6.6): `docker inspect --format '{{index .RepoDigests 0}}' "$(docker inspect -f '{{.Image}}' ksef-monitor)"`
- [x] (2026-12-07, sudo) **Przed merge:** `mv /volume1/docker/ksef_monitor/compose.yaml /volume1/docker/ksef_monitor/compose.yaml.pre-0.6.6` — `remote-deploy.sh` pracuje na `docker-compose.yml` (tworzy go z `deploy/synology/compose.yaml`, gdy brak) i woła `docker compose` bez `-f`; przy obu plikach Compose v2 wybiera `compose.yaml`, więc deploy wziąłby stary plik z obrazem z GHCR. Działający kontener nie zatrzymuje się od samego przeniesienia pliku
- [x] Digest 0.5.6 do wycofania: `ghcr.io/mlotocki2k/ksef_monitor@sha256:a65cc631f680b07271de9c96626c42db089d0e626a7b752de2e6d3bd0993e632`; backup `/data/db/invoices.db.backup-20261207` (`ok`, 80 faktur); `compose.yaml` → `compose.yaml.pre-0.6.6` (2026-12-07)
- [x] Uprawnienia: katalog `mlotocki:users` 755 — `cdeploy` NIE utworzy `docker-compose.yml` → tworzy go user (treść 1:1 z `deploy/synology/compose.yaml`, sha256 `aacf21f0…d7e3`) + `.env` z `MKSEF_TAG=latest` (ręczne `docker compose up` nie pobierze `:test`)
- [x] Stary compose PROD miał `restart: unless-stopped` i sieć `10.90.26.0/24` — dodane do szablonu w repo
- [x] (2026-12-07, ok/80) Backup bazy (spójna kopia działającego SQLite): `docker exec ksef-monitor python3 -c "import json,sqlite3; p=json.load(open('/data/config.json')).get('database',{}).get('path','/data/invoices.db'); sqlite3.connect(p).backup(sqlite3.connect(p+'.backup-20261207')); print('backup:', p+'.backup-20261207')"` (ścieżka bazy z `config.json`, domyślnie `/data/invoices.db`; kopia obok, w `./data` na hoście). Sprawdzenie kopii: `docker exec ksef-monitor python3 -c "import json,sqlite3; p=json.load(open('/data/config.json')).get('database',{}).get('path','/data/invoices.db')+'.backup-20261207'; c=sqlite3.connect(p); print(c.execute('pragma integrity_check').fetchone()[0], c.execute('select count(*) from invoices').fetchone()[0])"` → `ok <liczba faktur>`; bez `ok` — STOP
- [x] (2026-12-07) Porównanie compose: `ls /volume1/docker/ksef_monitor/` (nazwa pliku compose), potem porównać z `deploy/synology/compose.yaml` z repo (porty 8888/8999, bindy `./config.json:/data/config.json:ro` i `./data:/data`, `cap_drop: ALL` + 5 `cap_add`, `no-new-privileges`). Różnica w portach lub bindach = STOP przed merge: najpierw uzgodnić `deploy/synology/compose.yaml` (osobny commit na `release/0.6.6`), bo deploy podmieni compose na hoście
- [x] (2026-12-07: `monitoring.date_type = Invoicing` jawnie — bez zmiany) Config PROD: `grep -n date_type /volume1/docker/ksef_monitor/config.json` — brak klucza = nowy default `PermanentStorage`
- [ ] (pominięty decyzją usera 2026-12-07) user-test scenariuszy na TEST — decyzja usera 2026-12-07: pełny release

Agent po potwierdzeniu powyższego:
- [x] Merge `release/0.6.6` → `main` (`--no-ff`, `737ee7f`), push `origin main` (2026-12-07)
- [x] (2026-12-07) Run 2609 (push) — `deploy-prod` padł: pliki utworzone przez `sudo tee` miały 600, `cdeploy` nie czytał `docker-compose.yml`/`.env` (kontener 0.5.6 nietknięty); po `chmod 644` run 2610 (workflow_dispatch prod) success, health `{"status":"ok","version":"0.6.6","db_connected":true}`. Gitea CI na `main` success; `curl http://docker.krzewiny.net:8888/api/v1/monitor/health` → `"version":"0.6.6"`
- [x] (2026-12-07) metryki: `ksef_monitor_up 1`, świeży `last_check`, brak `auth_failures`, `token_valid_until NaN` (404 na PROD do 01.01.2027). Po pierwszym cyklu (≤ interwał pollingu): `curl -s http://docker.krzewiny.net:8999/metrics | grep -E '^ksef_(monitor_up|last_check_timestamp|auth_failures_total)'` — `monitor_up 1`, świeży `last_check`, brak nowych `auth_failures`; user: `docker logs --tail 200 ksef-monitor` bez błędów migracji (alembic) i z zakończonym cyklem; jedna faktura w UI
- [ ] (niepotrzebne 2026-12-07) **Wycofanie** (gdy health/cykl/migracje zawiodą): user na NAS — `docker stop ksef-monitor`; przywrócić bazę z `*.backup-20261207` (nadpisać plik bazy kopią); usunąć `docker-compose.yml`, przywrócić `compose.yaml.pre-0.6.6` → `compose.yaml` z `image:` ustawionym na zapisany digest (`ghcr.io/mlotocki2k/ksef_monitor@sha256:…`, nie `:latest`) i `docker compose up -d`; agent — `git revert -m 1 <merge>` na `main` dopiero za zgodą (kolejny push = kolejny deploy)
- [x] (2026-12-07) Tag `v0.6.6` (sync mirrora ręcznie: `POST push_mirrors-sync` — sam push tagu nie wywołał synchronizacji), release https://github.com/mlotocki2k/KSeF_Monitor/releases/tag/v0.6.6 („Latest”); GitHub: docker-publish `v0.6.6` i `main`, Unit Tests, CodeQL success. Tag `v0.6.6` na commicie merge (push na Gitea → mirror GitHub), GitHub release z `docs/releases/v0.6.6.md`
- [x] (2026-12-07) Zamknięte z komentarzem: Gitea #1/#2, GitHub #35
- [x] (2026-12-09) `test` przewinięty fast-forward do `main` (`737ee7f`); gałęzie `release/0.6.6` i `release/0.6.5` usunięte (lokalnie i na Gitei) — wynik sondy `dateRange` z `9e77c06` przeniesiony do ROADMAP/TODO

Po wydaniu 0.6.6 (na później, decyzja usera 2026-12-09 „ok”):
- [ ] Stare obrazy na PROD nie są sprzątane przez deploy (`cdeploy` nie zapisze `.deploy-images` w katalogu `mlotocki` 755). Ręcznie na NAS, co jakiś czas: `docker image ls gitea.krzewiny.net:3033/mlotocki/ksef_monitor` i `docker image prune -f` (tylko nieoznaczone `<none>`); albo dać `cdeploy` prawo zapisu w `/volume1/docker/ksef_monitor`
- [ ] Config PROD ma jawnie `monitoring.date_type: Invoicing` — rozważyć `PermanentStorage` (jedyny typ daty z gwarancją kompletności KSeF, `permanentStorageHwmDate`; domyślny od 0.6.5)

Aplikacja Docker — uruchamiana jako kontener (`docker-compose` / `docker stack`).
Wszystkie instrukcje CLI poniżej zakładają kontekst kontenera (`docker exec -it ksef-monitor ...`).

---

## Pre-prod (branch `test`, 0.5.3)

Release `test` → `main` gating: **manualny user-test + iOS app v1.1.1 w App Store** (patrz `memory/project_release_gating.md`).

> **2026-09-25:** warunek iOS spełniony — App Store serwuje Monitor KSeF **1.2.2** (wydanie 2026-08-20;
> sprawdzone `itunes.apple.com/lookup?id=6759834557`). Blokerem pozostaje **manualny user-test** (lista niżej).

### 0.5.2 baseline (UI auth audit remediation)
- [x] V5-12 cookie session
- [x] V5-13 user accounts + DB sessions + bootstrap admin
- [x] V5-14 middleware split (session resolver niezależny od auth gate)
- [x] V5-15 dark theme spójny z iOS
- [x] V5-16 fix `POST /monitor/trigger`
- [x] V5-17 fix PDF footer version (hardcoded v0.3 → `app.__version__`)

### 0.5.3 hotfixy (post user-test 0.5.2)
- [x] **Fresh install lockout** — bootstrap admin skipped przy auto-gen `auth_token`. Wizard `/ui/setup` jedyny entry point dla fresh install.
- [x] **Initial load: każda faktura odrzucona** — `_map_export_invoice` zaktualizowany do v2.4 `InvoiceMetadata` schema.
- [x] **Initial load: KSeF 21405** — 90-day window off-by-one (91-day inclusive). Fix: 89-day span + cursor +1.
- [x] **U-12 audit log silently dropped** — `alembic.ini` root WARNING → INFO.
- [x] **GUI: progress 50% pod "Ukończony"** — bump `windows_completed` na failure path. Nowy status `completed_with_errors`.
- [x] **GUI: per-window history** — phase 8 migration `initial_load_windows`, endpoint, toggle table.
- [x] **GUI: logo↔menu spacing** — `ml-2 sm:ml-4` na `<nav>`.
- [x] **iOS App Store status** — amber notice w `/ui/push` + README (historyczne — dot. TestFlight). **Nieaktualne od v1.1.2 (2026-07-08): parowanie push w App Store; README zaktualizowany.** Amber notice usunięty — `app/ui/templates/push.html` zawiera już tylko link „Pobierz Monitor KSeF z App Store” (sprawdzone 2026-09-25).

### User testing scenariuszy
- [ ] Fresh install (czysty volume): `/ui/login` → 303 → `/ui/setup` wizard → username/pass → login → dashboard
- [ ] Upgrade z v0.5.0 z istniejącym `auth_token`: bootstrap `admin` = `auth_token`, login, zmiana hasła w `/ui/account`
- [ ] Przycisk "Sprawdź" w navbar → status 200, flash "Check scheduled"
- [ ] Bearer `Authorization: Bearer <token>` curl na `/api/v1/invoices` → działa
- [ ] iOS pairing flow (push pairing code z `/ui/push` → App Store v1.1.2+)
- [ ] Rate limity: `/ui/login` 5/min, `/ui/setup` 3/min
- [ ] Password change → revoke wszystkich sesji → wymuszone ponowne logowanie
- [ ] Visual QA dark theme: navbar, dashboard, lista faktur, push, setup, login
- [ ] **Initial load fresh**: dłuższy zakres (>90 dni) → wszystkie okna succeed, faktury w DB, "Ukończony" 100%
- [ ] **Initial load history view**: toggle "Pokaż historię okien" → tabelka per-window, statusy OK/FAIL, durations
- [ ] **Audit log INFO**: `docker logs ksef-monitor 2>&1 | grep "UI login session created"` po loginie → widoczne
- [ ] Merge `test` → `main` (po zielonym user-test; warunek iOS spełniony — patrz wyżej)
- [ ] Docker image tag `v0.6.x` po merge (dziś `main` = 0.5.6)

---

## Follow-ups po 0.5.3 (non-blocking)

### UI auth enhancements
- [ ] Multi-user admin panel w UI (add/delete other users) — obecnie CLI-only (`python -m app.user_admin`)
- [ ] Opcjonalny 2FA / TOTP dla `/ui/login`
- [ ] Lista aktywnych sesji w `/ui/account` — revoke per-device
- [ ] Rotacja cookie value przy każdym requeście (defense-in-depth, session fixation)

### Theme
- [ ] Light-mode toggle (obecnie dark-only — aligned z iOS default appearance)
- [ ] Respektuj `prefers-color-scheme` media query (opcjonalnie)

### KSeF API — przestarzałe operacje (następna wersja, termin 15.06.2027)
- [x] `GET /v2/auth/{ref}` → `GET /v2/auth/rev2/{ref}` oraz `GET /v2/auth/sessions` → `/auth/sessions/rev2` (2026-12-07, `feature/ksef-tokens-2027-auth-rev2`; rev2 potwierdzone na TEST/DEMO/PROD).


### Ważność tokenów KSeF 2027 (przed 01.01.2027 / najpóźniej przed 30.11.2027)
Projekt rozporządzenia: nowe tokeny max 365 dni (w API bez `validTo` = 90 dni), tokeny sprzed 01.01.2027 do 30.11.2027, bez auto-odnawiania. `GET /tokens/rev2` z `validFrom`/`validTo` na PROD od 01.01.2027.
- [x] (2026-12-07) `_wait_for_auth_status` (`app/ksef_client.py:686-718`): kod 450 z detalem „Token poza okresem ważności” → czytelny błąd „token wygasł” + powiadomienie, zamiast `Unexpected processing code`.
- [x] (2026-12-07) Odczyt `validTo` po zalogowaniu (`GET /tokens/rev2`, 404 przed rev2 = brak danych, nie błąd) → metryka + Pushover przed wygaśnięciem (np. 14 i 3 dni).
- [x] (2026-12-07) `KSEF_TOKEN.md`: przy generowaniu tokenu ustawić ważność do 365 dni (pliku CONFIGURATION.md nie ma).
- Źródła (sprawdzone 30.11.2026): OpenAPI `api{,-demo,-test}.ksef.mf.gov.pl/docs/v2/openapi.json`, `CIRFMF/ksef-docs` `api-changelog.md` 2.10.0/2.10.1, artykuł ifirma 19.11.2026 (projekt rozporządzenia RCL 138/2026 — jeszcze nie ogłoszony). Pamięć: `project_ksef_token_validity_2027` (slug `-monitor-ksef-monitor-ksef-ios`).

---

## v0.6 (Lightweight Polling) — zaimplementowane, otwarte weryfikacje

Implementacja z `ROADMAP.md` §v0.6 (pkt 1–7) zamknięta na `test` (0.6.0–0.6.3);
adaptacja KSeF API 2.7.x/2.8.x (pkt 8): faza A = 0.6.4 (na `test`), faza B = 0.6.5 na `feat/ksef-api-2.8-phase-b`.
Kod bez zmian wymaga już tylko danych z żywego KSeF albo rolloutu PRD:

- [x] **Sonda granicy `dateRange` na TEST** (2026-09-28): span 89 / 90 / 99 / 100 dni → HTTP 200, 100 dni + 1 s i 101 dni → HTTP 400. Granica = dokładnie 100 dni; aplikacja zostaje przy 99 dniach (margines). Wynik przeniesiony 2026-12-09 z `release/0.6.5` (`9e77c06`). Dawny opis: czy da się odpytywać pełne 100 dni zamiast 99 — `examples/probe_date_range.py` (7 wywołań metadata, sesja unieważniana na końcu):
  ```bash
  read -rs KSEF_TOKEN && export KSEF_TOKEN   # token TEST, bez echa
  export KSEF_NIP=<nip>
  python examples/probe_date_range.py
  ```
  Wynik (max przyjęty span) wpisać do `ROADMAP.md` §v0.6 pkt 8.
- [x] **0.6.5: `dateRange` 90 → 100 dni** (`MAX_DATE_RANGE_DAYS`, `MAX_WINDOW_DAYS`; span 99 dni) — live spec PRD z „100 dni w strefie UTC” potwierdzony 25.09.2026.
- [x] **0.6.5: baseline `spec/openapi.json` (PRD) → 2.8.1.**
- [ ] **E2E UPO** na żywym KSeF — wymaga tokenu z uprawnieniem `Introspection` (§4).
- [ ] **E2E logowania certyfikatem XAdES** — wymaga prawdziwego `.p12` (§7).
- [ ] **Operacyjne potwierdzenie limitów TEST = PRD** (§5).
- [ ] (Opcjonalnie) wrapper `/testdata/rate-limits` — endpoint już dostępny na TEST (§5).
- [x] Issues bota driftu Gitea #4, #5 zamknięte 25.09.2026 (po pushu 0.6.4). Po pushu 0.6.5: zamknąć Gitea #6 i GitHub #67/#68/#69 (drift), odpowiedzieć na issues zależności.

---

## Znane problemy (v0.5.3 test)

- `POST /api/v1/monitor/trigger` pre-V5-16 zwracał `Trigger failed` (phantom API call). Naprawione w `508d930`.
- PDF footer pre-V5-17 pokazywał `KSeF Monitor v0.3` (hardcoded). Naprawione w `85debc0`.
- Docker pre-commit hook secret-scan może tłumaczyć długie bcrypt hashe w testach. Obchodzone przez `_secret-scan.conf` allowlist.

## Stan branchy (versions audit)

Stan 2026-09-25 (`git show origin/<branch>:…`):

| Branch | `app/__init__.py` | `pyproject.toml` | PDF footer | Migracje alembic |
|---|---|---|---|---|
| `main` | `"0.5.6"` ✓ | `"0.5.6"` ✓ | `v{{ app_version }}` ✓ | phase1–8 |
| `test` | `"0.6.4"` ✓ | `"0.6.4"` ✓ | `v{{ app_version }}` ✓ | phase1–8 |
| `feat/ksef-api-2.8-phase-b` | `"0.6.5"` ✓ | `"0.6.5"` ✓ | `v{{ app_version }}` ✓ | phase1–8 |

Niespójność wersji na `main` (2.0.0 / 0.4.0 / v0.3) zniknęła, gdy na `main` weszły wydania 0.5.2 i 0.5.3
(`b21ea8a`, `44cd16c` — UI auth V5-12…V5-17). `test` wyprzedza `main` o 59 commitów (po merge 0.6.4); `main` ma 23 commity
spoza `test` — cherry-picki i backporty: sync spec OpenAPI, bump zależności (cryptography, fastapi/starlette),
poprawki CI etykiet issue, webhook `allow_private_network`, runtime bez pip, usunięcie ostrzeżenia App Store.

---

## Docker deployment scenarios pending test

Sprawdzić każdy wariant konfiguracji w docker-compose:

- [ ] **Dev**: `auth_token=""` → middleware bez auth gate, cookie session niezależny, `/ui/login` + `/ui/account` muszą działać
- [ ] **Prod direct, fresh install (auto-gen token)**: `auth_token=""` w config + `api.enabled=true` → token auto-gen, **bootstrap SKIPPED**, `/ui/login` → 303 → `/ui/setup` wizard
- [ ] **Prod direct, operator-supplied token**: `auth_token` ustawiony przez operatora → bootstrap admin = ten token, login OK
- [ ] **Prod + reverse-proxy (`ui_public=true`)**: UI bypass, ale cookie resolver wciąż populuje `ui_username` → navbar kompletny, `/ui/account` działa
- [ ] **Docker Swarm + secrets**: `API_AUTH_TOKEN` z secret file → operator-supplied path, bootstrap admin przy pustej DB
- [ ] **Upgrade 0.5.0 → 0.5.3**: `alembic upgrade head` doda phase5/6/7/8 (ui_users + ui_sessions + ui_login_attempts + initial_load_windows); main.py bootstrap → `admin` z istniejącym `auth_token`
- [ ] **Upgrade 0.5.6 (`main`) → 0.6.x**: te same migracje phase1–8 po obu stronach — start bez zmian schematu, dane i sesje UI zachowane

---

## Komendy do testu (kontekst docker)

```bash
# Lista kont UI
docker exec -it ksef-monitor python -m app.user_admin list

# Dodanie usera
docker exec -it ksef-monitor python -m app.user_admin add <username>

# Reset hasła (revoke wszystkich sesji użytkownika)
docker exec -it ksef-monitor python -m app.user_admin reset-password <username>

# Usunięcie usera (refuses last user)
docker exec -it ksef-monitor python -m app.user_admin delete <username>

# Czyszczenie wygasłych sesji
docker exec -it ksef-monitor python -m app.user_admin cleanup-sessions
```

Logi bootstrap admin:
```bash
docker logs ksef-monitor 2>&1 | grep -i "Bootstrap: created"
```
