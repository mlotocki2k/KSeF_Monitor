"""Self-tests of tests/spec_contract.py: a validator that cannot reject anything would let
wrong KSeF mocks pass silently."""

from tests.spec_contract import validate

GOOD_TOKEN = {"token": "T", "validUntil": "2099-01-01T00:00:00Z"}


def test_accepts_valid_payload():
    assert validate("AuthenticationTokenRefreshResponse", {"accessToken": GOOD_TOKEN}) == []


def test_rejects_missing_required_key():
    errs = validate("AuthenticationTokenRefreshResponse", {"accessToken": {"token": "T"}})
    assert any("validUntil" in e and "required" in e for e in errs)
    assert validate("AuthenticationTokenRefreshResponse", {})


def test_rejects_wrong_type_and_naive_datetime():
    assert validate("TokenInfo", {"token": 5, "validUntil": "2099-01-01T00:00:00Z"})
    assert validate("TokenInfo", {"token": "T", "validUntil": "2099-01-01T00:00:00"})  # no tz
    assert validate("TokenInfo", ["not", "an", "object"])


def test_rejects_out_of_enum_and_bad_length():
    bad_enum = {"type": "nip", "value": "1234567890"}
    assert any("enum" in e for e in validate("AuthenticationContextIdentifier", bad_enum))
    assert validate("AuthenticationContextIdentifier", {"type": "Nip", "value": "1234567890"}) == []
    assert any("minLength" in e or "maxLength" in e
               for e in validate({"$ref": "#/components/schemas/ReferenceNumber"}, "short"))


def test_rejects_out_of_range_number_and_array_bounds():
    assert any("below minimum" in e for e in validate({"type": "integer", "minimum": 1}, 0))
    assert any("above maximum" in e for e in validate({"type": "number", "maximum": 1.5}, 2))
    assert validate({"type": "integer", "minimum": 1, "exclusiveMinimum": True}, 1)
    assert validate({"type": "integer", "exclusiveMaximum": 5}, 5)
    assert validate({"type": "integer"}, True)  # bool is not an integer
    assert any("minItems" in e for e in validate({"type": "array", "minItems": 2, "items": {}}, [1]))
    assert any("maxItems" in e for e in validate({"type": "array", "maxItems": 1, "items": {}}, [1, 2]))


def test_pattern_is_checked():
    ok = "1234567890-20260101-ABCDEF123456-AB"
    assert validate("KsefNumber", ok) == []
    assert any("pattern" in e for e in validate("KsefNumber", "1234567890-20260101-abcdef123456-AB"))


def test_validates_against_other_spec_file():
    """`spec=` selects another file under spec/ (TokenStatusResponseRev2 is checked on TEST 2.11.0)."""
    from tests.spec_contract import assert_matches

    ident = {"type": {"code": "Nip", "rawCode": "Nip", "displayName": "NIP"}, "value": "5265877635"}
    body = {
        "referenceNumber": "20251010-EC-1DCE3E3000-12ECB5B36E-45",
        "authorIdentifier": ident, "contextIdentifier": ident,
        "description": "Monitor KSeF token",
        "requestedPermissions": [{"code": "InvoiceRead", "rawCode": "InvoiceRead",
                                  "displayName": "Przeglądanie faktur"}],
        "dateCreated": "2026-12-01T10:00:00+00:00", "validFrom": "2026-12-01T10:00:00+00:00",
        "validTo": "2027-11-30T23:00:00+00:00",
        "status": {"code": "Active", "rawCode": "Active", "displayName": "Token aktywny"},
    }
    assert validate("TokenStatusResponseRev2", body, spec="openapi-test.json") == []
    assert_matches("TokenStatusResponseRev2", body, spec="openapi-test.json")

    broken = {k: v for k, v in body.items() if k != "validTo"}
    assert any("validTo" in e and "required" in e
               for e in validate("TokenStatusResponseRev2", broken, spec="openapi-test.json"))
    naive = dict(body, validTo="2027-11-30T23:00:00")
    assert validate("TokenStatusResponseRev2", naive, spec="openapi-test.json")


def test_default_spec_is_still_prod_openapi_json():
    assert validate("AuthenticationOperationStatusResponseRev2", {"startDate": "2026-12-04T10:00:00Z"})
    ok = {"startDate": "2026-12-04T10:00:00Z",
          "authenticationMethodInfo": {"category": {"code": "Token", "rawCode": "Token",
                                                    "displayName": "Token"},
                                       "code": "token", "displayName": "Token KSeF"},
          "status": {"code": 200, "description": "ok"}}
    assert validate("AuthenticationOperationStatusResponseRev2", ok) == []
