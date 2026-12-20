"""GET /api/languages and GET /api/health."""
from __future__ import annotations

from api_helpers import EXPECTED_LANGUAGES, PROVIDER_KEYS, json_body


def test_languages_lists_the_five_targets(backend):
    r = backend.client.get("/api/languages")
    assert r.status_code == 200, r.text
    body = json_body(r)
    assert [lang.get("code") for lang in body] == [lang["code"] for lang in EXPECTED_LANGUAGES]
    assert body == EXPECTED_LANGUAGES


def test_health_reports_mock_mode_providers_and_limits(backend):
    r = backend.client.get("/api/health")
    assert r.status_code == 200, r.text
    body = json_body(r)
    assert body.get("status") == "ok", body
    assert body.get("mock") is True, f"DUBBING_MOCK=1 must be reported as mock: true: {body}"
    providers = body.get("providers") or {}
    missing = [k for k in PROVIDER_KEYS if k not in providers]
    assert not missing, f"health.providers lacks {missing}: {providers}"
    assert {k: providers[k] for k in PROVIDER_KEYS} == {k: "mock" for k in PROVIDER_KEYS}, \
        f"DUBBING_MOCK=1 must force every provider to 'mock': {providers}"
    limits = body.get("limits") or {}
    assert float(limits.get("max_upload_mb")) == 500, limits
    assert float(limits.get("max_duration_sec")) == 300, limits


def test_health_reflects_overridden_limits(backend_factory):
    server = backend_factory(MAX_UPLOAD_MB=1)
    limits = server.health().get("limits") or {}
    assert float(limits.get("max_upload_mb")) == 1, limits
