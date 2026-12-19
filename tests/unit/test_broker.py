"""Unit tests: the lifecycle rules, each named after a real key failure we saw."""

import importlib.util
import json
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
KEY = "test-signing-key"


def load_broker():
    spec = importlib.util.spec_from_file_location("broker", SRC / "broker.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["broker"] = module
    spec.loader.exec_module(module)
    module._keys.clear()
    module._usage.clear()
    module._journal.clear()
    module.JOURNAL_PATH = ""
    module.UPSTREAM_KEY = "the-real-upstream-key"
    return module


def minted(b, scopes=("models:invoke",), ttl=3600, agent="agent-1"):
    return b.mint_key(agent, list(scopes), ttl, key=KEY)


# --- MINT: the key IS the lifecycle ---------------------------------------------

def test_the_broker_key_expires_before_it_can_leak():
    b = load_broker()
    _, payload = minted(b, ttl=300)
    assert payload["exp"] - payload["iat"] == 300  # the TTL is the blast radius


def test_expiry_is_checked_not_hoped_for():
    # the source lab's key had an unrecorded expiresAt and went dark silently;
    # here expiry is enforced at verify time, every time
    b = load_broker()
    token, payload = minted(b, ttl=5)
    ok, reason, _ = b.verify_key(token, "models:invoke", key=KEY,
                                 now=payload["exp"] + 1)
    assert not ok and reason == "expired"


def test_keys_are_scoped_not_shared():
    # the standing shared key was "a shared password with better logging"
    b = load_broker()
    token, _ = minted(b, scopes=("telemetry:read",))
    ok, reason, _ = b.verify_key(token, "models:invoke", key=KEY)
    assert not ok and reason == "scope"


def test_every_key_has_a_record_from_birth():
    # unlike the source lab: no list endpoint there; here the registry knows
    b = load_broker()
    token, payload = minted(b)
    assert payload["id"] in b._keys
    assert b._keys[payload["id"]]["agent"] == "agent-1"


# --- REVOKE: instant incident response -------------------------------------------

def test_revocation_is_instant_and_beats_expiry():
    b = load_broker()
    token, payload = minted(b, ttl=86400)  # a day-long key
    assert b.revoke_key(payload["id"]) is True
    ok, reason, _ = b.verify_key(token, "models:invoke", key=KEY)
    assert not ok and reason == "revoked"


def test_revoking_an_unknown_key_is_a_no_op():
    b = load_broker()
    assert b.revoke_key("bk-ghost") is False


# --- ROTATE: the client-side rotation event that no longer exists ------------------

def test_upstream_rotation_touches_no_client():
    b = load_broker()
    token, payload = minted(b, ttl=3600)
    old_fp = b.rotate_upstream("a-new-real-key")
    # the broker key is untouched and still verifies
    ok, reason, _ = b.verify_key(token, "models:invoke", key=KEY)
    assert ok and reason == "ok"


def test_rotation_records_fingerprints_never_keys():
    b = load_broker()
    old_fp = b.rotate_upstream("new-key-material")
    assert old_fp is not None and len(old_fp) == 12
    raw = json.dumps(b._journal)
    assert "new-key-material" not in raw          # the key itself never appears
    assert "old_fingerprint" in raw               # the audit trail does


# --- the injection seam --------------------------------------------------------------

def test_forward_injects_the_real_key_never_returns_it():
    b = load_broker()
    captured = {}

    class FakeResponse:
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"model":"m","choices":[]}'

    def fake_urlopen(request, timeout=None):
        captured["auth"] = request.headers.get("Authorization")
        return FakeResponse()

    b.urllib.request.urlopen = fake_urlopen
    b.UPSTREAM_URL = "https://upstream.example"
    b.UPSTREAM_KEY = "the-real-upstream-key"
    status, response = b.forward(b'{"model":"m","messages":[]}', "m")
    assert status == 200
    assert captured["auth"] == "Bearer the-real-upstream-key"


def test_tampered_broker_key_fails():
    b = load_broker()
    token, payload = minted(b, scopes=("models:invoke", "models:mutate"))
    # forge: widen scopes, keep signature
    import base64
    forged_b64 = base64.urlsafe_b64encode(json.dumps(
        dict(payload, scopes=["models:invoke", "models:mutate", "admin:all"]),
        sort_keys=True).encode()).decode().rstrip("=")
    kid, _, sig = token.split(".")
    ok, reason, _ = b.verify_key(f"{kid}.{forged_b64}.{sig}", "admin:all", key=KEY)
    assert not ok and reason == "bad signature"


# --- attribution ------------------------------------------------------------------------

def test_usage_is_attributed_per_key():
    # the source lab's quota was per-subscription, never per-key
    b = load_broker()
    _, p1 = minted(b, ttl=60, agent="one")
    _, p2 = minted(b, ttl=60, agent="two")
    b.note_usage(p1["id"])
    b.note_usage(p1["id"])
    b.note_usage(p2["id"])
    assert b._usage[p1["id"]]["requests"] == 2
    assert b._usage[p2["id"]]["requests"] == 1


def test_the_journal_never_contains_a_credential():
    b = load_broker()
    token, payload = minted(b)
    b.verify_key(token, "models:invoke", key=KEY)
    b.revoke_key(payload["id"])
    raw = json.dumps(b._journal)
    assert token not in raw and "the-real-upstream-key" not in raw
    assert payload["id"] in raw
