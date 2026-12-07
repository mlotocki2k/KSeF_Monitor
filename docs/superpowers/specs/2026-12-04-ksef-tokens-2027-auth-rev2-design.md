# Tokeny KSeF 2027 + migracja auth rev2 — projekt (krótki)

Data: 2026-12-04 · Repo: `ksef_monitor_v0_1` (Docker monitor) · Gałąź docelowa: `test` · Zatwierdzone przez usera 2026-12-04.

## Po co

Od 01.01.2027 nowe tokeny KSeF mają ważność max 365 dni (domyślnie 90), tokeny sprzed 2027 są ważne do 30.11.2027, bez auto-odnawiania. 15.06.2027 KSeF wyłącza `GET /auth/{referenceNumber}` i `GET /auth/sessions` (potem `410 Gone`). Dziś nieudane logowanie kończy się ogólnym „Cannot query invoices: authentication failed" — użytkownik nie wie, że token wygasł.

## Cele

1. **Czytelne błędy logowania** — kod statusu operacji uwierzytelnienia ≠ 100/200 → komunikat z przyczyną (kod, opis i szczegóły z KSeF) + podpowiedź, co zrobić. Trafia do istniejącego powiadomienia o błędzie cyklu i do metryki `ksef_auth_failures_total{status_code}`.
   - 450 — token (wygasły, unieważniony, nieaktywny, zły kontekst) → wygeneruj nowy token w KSeF (ważność do 365 dni) i podmień `ksef.token`.
   - 460 — certyfikat (nieważny, odwołany, zawieszony, łańcuch) → sprawdź / wymień certyfikat.
   - 415 — brak uprawnień w kontekście NIP.
   - 425 — uwierzytelnienie unieważnione.
   - 470 / 480 — zablokowane; kontakt z MF.
   - inny — opis z KSeF.
2. **Migracja na rev2** — `GET /auth/rev2/{referenceNumber}` zamiast `GET /auth/{referenceNumber}`, `GET /auth/sessions/rev2` zamiast `GET /auth/sessions`. Bez wariantu zapasowego: endpointy istnieją na TEST/DEMO/PROD (sonda 2026-12-04: 401 bez tokenu na wszystkich; 200 z tokenem na TEST). W rev2 `authenticationMethodInfo.category` to obiekt `{code, rawCode, displayName}` (`AuthenticationMethodCategoryRev2`), nie string.
3. **Ostrzeżenie przed wygaśnięciem tokenu** — tylko `auth_method = token`. Raz na 24 h (po cyklu monitoringu) `GET /tokens/rev2/{referenceNumber}`, gdzie `referenceNumber` = pierwszy segment tokenu (`<ref>|<kontekst>|<hash>`). Sesja zalogowana tokenem widzi status własnego tokenu (zweryfikowane na TEST 2026-12-04: 200, `validTo`, `status.code = Active`).
   - metryka `ksef_token_valid_until_timestamp_seconds` (Gauge, unix time `validTo`);
   - powiadomienie, gdy do `validTo` zostało ≤ 14 dni i ponownie ≤ 3 dni (zwykły kanał `send_notification`, priorytet 0 / 1); jedno powiadomienie na próg i `validTo` (pamięć procesu);
   - `404` (DEMO/PROD przed 30.12.2026 / 01.01.2027) i inne błędy = brak danych: log debug/warning, bez powiadomienia, bez wpływu na cykl.
4. **Dokumentacja** — README/CONFIGURATION/KSEF_TOKEN: przy generowaniu tokenu ustawić ważność do 365 dni; opis ostrzeżeń i metryki.

## Poza zakresem

Ostrzeżenia o wygasaniu certyfikatu XAdES; tworzenie/odnawianie tokenów przez API; podbicie wersji aplikacji (0.6.6 — osobna decyzja); trwałe (DB) zapamiętywanie wysłanych ostrzeżeń.

## Anty-cele

Odczyt ważności nie może przerwać ani spowolnić cyklu monitoringu; żaden błąd w tej ścieżce nie generuje powiadomienia o błędzie. Token ani jego numer referencyjny nie trafiają do logów.

## Podejścia (rozważone)

- **Wybrane:** rev2 bez fallbacku + odczyt `validTo` z `GET /tokens/rev2/{ref}` z prefiksu tokenu. Najmniej kodu, endpointy potwierdzone na żywo.
- Odrzucone: fallback rev2 → stary endpoint (zbędny — rev2 jest wszędzie; dodatkowy kod do usunięcia w czerwcu 2027); lista `GET /tokens/rev2` + szukanie własnego tokenu (stronicowanie, więcej uprawnień, ten sam wynik); konfigurowana ręcznie data ważności (rozjeżdża się z KSeF).

## Decyzje zostawione wykonawcy

Nazwy metod/atrybutów, dokładne brzmienie komunikatów (EN, jak reszta logów i powiadomień), miejsce wywołania dobowego odczytu w `InvoiceMonitor._check_and_drain`.

## Testy

Pisze inny model niż implementujący (Sonnet), na podstawie tego dokumentu i planu, przed implementacją. Mocki zgodne z `spec/openapi*.json` (walidator `tests/spec_contract.py`). Po implementacji: weryfikacja na żywo na KSeF TEST (logowanie tokenem i certyfikatem przez rev2, odczyt `validTo`).
