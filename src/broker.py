"""A key broker: API keys with a lifecycle, backed by one secret nobody holds.

The problem this component exists for was measured, not imagined, on the
source lab: long-lived API keys whose expiry nobody recorded (the stack
goes dark on a date no one wrote down), with no list endpoint, ambiguous
deletes, no per-key usage attribution, and a standing shared credential
that is "a shared password with better logging".

The broker inverts the trust shape. Callers no longer hold the real
upstream credential at all. They hold a *broker key* — the same
passport-shaped token (id.body.signature) with scopes, a short TTL, and
revocation — and the real upstream key lives only inside the broker:

  MINT     a caller receives a broker key: scoped, short-lived, signed.
           It IS the API key now — and it expires before it can leak.
  USE      a call presents its broker key; the broker verifies scope,
           expiry, and revocation, injects the REAL upstream credential,
           forwards, and journals the usage under the broker key's id —
           the per-key attribution the upstream never provided.
  REVOKE   instant, mid-life, beats expiry — the incident response the
           90-day cap pretends to provide.
  ROTATE   the upstream credential rotates with one Secret change.
           No client notices. Rotation stops being a client release.

The real key is never returned, logged, or journaled; the journal records
broker-key ids, scopes, and usage only. Verification is self-contained
(signed body embedded in the token), so the hot path makes no external
call.

Honest limits, stated: the broker is a single point of trust — it holds
the real key, and its own admin surface (mint, rotate) is unauthenticated
in this quickstart and must be gated by your ingress in any real
deployment; and the broker key is still a bearer token — possession is
authorization until bound to a channel.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

CONFIG_PATH = os.environ.get("BROKER_CONFIG", "/etc/key-broker/policy.yaml")
JOURNAL_PATH = os.environ.get("BROKER_JOURNAL", "")
SIGNING_KEY = os.environ.get("BROKER_SIGNING_KEY", "")
UPSTREAM_URL = os.environ.get("BROKER_UPSTREAM_URL", "").rstrip("/")
UPSTREAM_KEY = os.environ.get("BROKER_UPSTREAM_KEY", "")
PATH_MODE = os.environ.get("BROKER_PATH_MODE", "") == "gateway"

log = logging.getLogger("key-broker")

# --- state --------------------------------------------------------------------

_keys = {}         # broker key id -> payload {agent, scopes, iat, exp, revoked}
_usage = {}        # broker key id -> {"requests": n, "last_ts": t}
_journal = []


def record(event, **fields):
    entry = {"ts": time.time(), "event": event, **fields}
    _journal.append(entry)
    if JOURNAL_PATH:
        with open(JOURNAL_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    return entry


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


# --- broker keys (passport-shaped) ---------------------------------------------

def _sign(bytes_, key):
    return hmac.new(key.encode(), bytes_, hashlib.sha256).hexdigest()


def mint_key(agent_id, scopes, ttl_seconds, key=None):
    """MINT a broker key. It IS the caller's API key now."""
    key = key or SIGNING_KEY
    if not key:
        raise ValueError("BROKER_SIGNING_KEY is not set")
    if not isinstance(scopes, list) or not scopes:
        raise ValueError("scopes must be a non-empty list")
    key_id = "bk-" + secrets.token_hex(8)
    payload = {
        "id": key_id,
        "agent": agent_id,
        "scopes": sorted(set(scopes)),
        "iat": int(time.time()),
        "exp": int(time.time()) + int(ttl_seconds),
        "revoked": False,
    }
    body_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, sort_keys=True).encode()).decode().rstrip("=")
    token = f"{key_id}.{body_b64}.{_sign(body_b64.encode(), key)}"
    _keys[key_id] = payload
    record("minted", key_id=key_id, agent=agent_id,
           scopes=payload["scopes"], exp=payload["exp"])
    return token, payload


def verify_key(token, required_scope, key=None, now=None):
    """Signature, expiry, revocation, scope — the passport's four checks."""
    key = key or SIGNING_KEY
    now = now if now is not None else time.time()
    if not isinstance(token, str) or token.count(".") != 2:
        return False, "malformed", None
    key_id, body_b64, signature = token.split(".")
    try:
        payload = json.loads(base64.urlsafe_b64decode(body_b64 + "===").decode())
    except Exception:  # noqa: BLE001
        return False, "malformed", None
    if payload.get("id") != key_id or key_id not in _keys:
        return False, "unknown key", None
    if not hmac.compare_digest(_sign(body_b64.encode(), key), signature):
        record("use_failed", key_id=key_id, reason="bad signature")
        return False, "bad signature", payload
    if payload["exp"] <= now:
        record("use_failed", key_id=key_id, reason="expired")
        return False, "expired", payload
    if _keys[key_id]["revoked"]:
        record("use_failed", key_id=key_id, reason="revoked")
        return False, "revoked", payload
    if required_scope is not None and required_scope not in payload["scopes"]:
        record("use_failed", key_id=key_id, reason="scope",
               required=required_scope)
        return False, "scope", payload
    return True, "ok", payload


def revoke_key(key_id):
    """REVOKE: instant, mid-life. Beats both expiry and the upstream's
    90-day 'lifecycle'."""
    if key_id not in _keys:
        return False
    _keys[key_id]["revoked"] = True
    record("revoked", key_id=key_id)
    return True


def rotate_upstream(new_key):
    """ROTATE: swap the real credential. Clients hold broker keys, so no
    client-side rotation event exists. Returns the old key's fingerprint,
    never the key."""
    global UPSTREAM_KEY
    if not new_key:
        return None
    old_fp = hashlib.sha256(UPSTREAM_KEY.encode()).hexdigest()[:12] if UPSTREAM_KEY else None
    UPSTREAM_KEY = new_key
    record("upstream_rotated", old_fingerprint=old_fp,
           new_fingerprint=hashlib.sha256(new_key.encode()).hexdigest()[:12])
    return old_fp


def forward(body_bytes, model=None):
    """Inject the REAL credential and forward. It exists only here."""
    if not UPSTREAM_URL:
        raise ValueError("BROKER_UPSTREAM_URL is not set")
    if PATH_MODE and model:
        url = f"{UPSTREAM_URL}/ai-models/{model}/v1/chat/completions"
    else:
        url = f"{UPSTREAM_URL}/v1/chat/completions"
    request = urllib.request.Request(
        url, data=body_bytes,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {UPSTREAM_KEY}"} if UPSTREAM_KEY else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def note_usage(key_id):
    state = _usage.setdefault(key_id, {"requests": 0, "last_ts": 0})
    state["requests"] += 1
    state["last_ts"] = time.time()


# --- http ---------------------------------------------------------------------

CONFIG = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _respond(self, status, payload, headers=None):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        self._raw_body = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(self._raw_body)
        except json.JSONDecodeError:
            return None
        return body if isinstance(body, dict) else None

    def _bearer(self):
        auth = self.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else None

    def do_GET(self):  # noqa: N802 - http.server naming
        path = self.path.rstrip("/")
        if path in ("/healthz", "/readyz"):
            self._respond(200, {"status": "ok", "keys": len(_keys),
                                "revoked": sum(1 for k in _keys.values() if k["revoked"])})
            return
        if path == "/api/v1/usage":
            # per-key attribution the upstream never provided
            rows = []
            for key_id, state in _usage.items():
                payload = _keys.get(key_id, {})
                rows.append({
                    "key_id": key_id,
                    "agent": payload.get("agent"),
                    "scopes": payload.get("scopes"),
                    "requests": state["requests"],
                    "last_ts": state["last_ts"],
                    "revoked": payload.get("revoked", False),
                    "expired": payload.get("exp", 0) <= time.time(),
                })
            self._respond(200, rows)
            return
        if path == "/api/v1/journal":
            self._respond(200, _journal[-100:])
            return
        self._respond(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802 - http.server naming
        path = self.path.rstrip("/")
        body = self._read_body()
        if body is None:
            self._respond(400, {"error": "body is not a JSON object"})
            return

        # The mint/rotate surface is the trust boundary. Gate it at your
        # ingress in any real deployment; this quickstart states that.
        if path == "/api/v1/keys":
            for field in ("agent_id", "scopes", "ttl_seconds"):
                if field not in body:
                    self._respond(400, {"error": f"{field} is required"})
                    return
            try:
                token, payload = mint_key(body["agent_id"], body["scopes"],
                                          body["ttl_seconds"])
            except ValueError as error:
                self._respond(400, {"error": str(error)})
                return
            self._respond(201, {"token": token, "key": payload})
            return
        if path == "/api/v1/revoke":
            if "key_id" not in body:
                self._respond(400, {"error": "key_id is required"})
                return
            done = revoke_key(body["key_id"])
            self._respond(200 if done else 404, {"revoked": done})
            return
        if path == "/api/v1/rotate":
            if "upstream_key" not in body:
                self._respond(400, {"error": "upstream_key is required"})
                return
            old_fp = rotate_upstream(body["upstream_key"])
            self._respond(200, {"rotated": True,
                                "old_fingerprint": old_fp})
            return

        # The hot path: a caller presents its broker key, the broker
        # injects the real credential and forwards.
        if path == "/v1/chat/completions":
            token = self._bearer()
            if not token:
                self._respond(401, {"error": "missing broker key"})
                return
            ok, reason, payload = verify_key(token, "models:invoke")
            if not ok:
                self._respond(401, {"error": reason})
                return
            model = body.get("model", "") or ""
            try:
                status, response = forward(self._raw_body, model)
            except ValueError as error:
                self._respond(503, {"error": str(error)})
                return
            except Exception as error:  # noqa: BLE001
                self._respond(502, {"error": f"upstream failure: {type(error).__name__}"})
                return
            note_usage(payload["id"])
            record("used", key_id=payload["id"], agent=payload["agent"],
                   status=status)
            try:
                parsed = json.loads(response) if response else {}
            except Exception:  # noqa: BLE001 - pass the upstream's bytes through
                self._respond(status, {"raw": response[:200].decode("utf-8", "replace")})
                return
            self._respond(status, parsed)
            return
        self._respond(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        return


class Server(ThreadingHTTPServer):
    request_queue_size = 128


def main():
    global CONFIG  # noqa: PLW0603 - set once
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    CONFIG = load_config()
    if not SIGNING_KEY:
        log.warning("BROKER_SIGNING_KEY unset — minting fails closed")
    listen = os.environ.get("BROKER_LISTEN", "0.0.0.0:8080")
    host, _, port = listen.rpartition(":")
    log.info("key broker on %s (upstream %s)", listen,
             UPSTREAM_URL or "(unset)")
    Server((host or "0.0.0.0", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
