"""safe_error_code: short identifier-like codes only, never messages or bodies."""

import httpx
import pytest

from app.providers.directory_http import safe_error_code


@pytest.mark.parametrize(
    "response, expected",
    [
        # Google Admin SDK (legacy shape seen on a real tenant): int code, reason only
        (httpx.Response(400, json={"error": {"code": 400, "message": "Invalid Input",
                                             "errors": [{"message": "Invalid Input", "domain": "global", "reason": "invalid"}]}}),
         "HTTP 400 invalid"),
        # Google canonical status plus reason
        (httpx.Response(400, json={"error": {"code": 400, "message": "Bad", "status": "INVALID_ARGUMENT",
                                             "errors": [{"reason": "badRequest"}]}}),
         "HTTP 400 INVALID_ARGUMENT badRequest"),
        (httpx.Response(403, json={"error": {"code": 403, "status": "PERMISSION_DENIED"}}), "HTTP 403 PERMISSION_DENIED"),
        # OAuth token endpoint
        (httpx.Response(401, json={"error": "unauthorized_client", "error_description": "Client is unauthorized"}),
         "HTTP 401 unauthorized_client"),
        # Microsoft Graph string code
        (httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}}),
         "HTTP 403 Authorization_RequestDenied"),
        # duplicates collapse
        (httpx.Response(404, json={"error": {"code": "notFound", "errors": [{"reason": "notFound"}]}}), "HTTP 404 notFound"),
        # nothing usable
        (httpx.Response(500, text="<html>oops</html>"), "HTTP 500"),
        (httpx.Response(500, json=["x"]), "HTTP 500"),
        (httpx.Response(404, json={"error": {"code": 404}}), "HTTP 404"),
    ],
)
def test_codes(response, expected):
    assert safe_error_code(response) == expected


@pytest.mark.parametrize(
    "error",
    [
        "token fake-SECRET-abc expired",  # spaces: free text, dropped
        {"code": "ok", "status": "user alex@acme.example not found", "errors": [{"reason": "x y"}]},
        {"errors": [{"reason": "a" * 80}]},  # too long
        {"status": "<script>"},
        "acme.example",  # a domain
        {"code": "signops-test.example.net", "errors": [{"reason": "ya29.a0Af-tokenlike"}]},  # dotted values
        {"status": "a.b"},
    ],
)
def test_free_text_and_odd_values_are_never_echoed(error):
    out = safe_error_code(httpx.Response(400, json={"error": error, "secret": "fake-SECRET-DO-NOT-LEAK"}))
    assert "SECRET" not in out and "@" not in out and "<" not in out and " y" not in out
    assert "." not in out
    assert out.startswith("HTTP 400")
    assert len(out) <= len("HTTP 400 ") + 3 * 65


def test_dotted_values_are_dropped_but_plain_codes_kept():
    res = httpx.Response(404, json={"error": {"code": "acme.example", "status": "NOT_FOUND",
                                              "errors": [{"reason": "token.part.two"}]}})
    assert safe_error_code(res) == "HTTP 404 NOT_FOUND"
