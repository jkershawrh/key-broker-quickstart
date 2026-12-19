"""End-to-end: mint → call through the broker → rotate upstream mid-flight → revoke."""

import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


UPSTREAM_KEYS = {"current": "real-key-1"}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    b = load("broker_e2e", SRC / "broker.py")
    b.SIGNING_KEY = "e2e-key"
    b._keys.clear(); b._usage.clear(); b._journal.clear()
    b.JOURNAL_PATH = ""

    # an upstream that records WHICH credential it saw
    seen = {}

    class MockUpstream(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            seen["auth"] = self.headers.get("Authorization")
            body = json.dumps({"model": "m", "choices": [{"message": {"content": "ok"}}],
                                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): return

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstream)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    b.UPSTREAM_URL = f"http://127.0.0.1:{upstream.server_address[1]}"
    b.UPSTREAM_KEY = UPSTREAM_KEYS["current"]

    server = b.Server(("127.0.0.1", 0), b.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield b, port, seen
    server.shutdown(); upstream.shutdown()


def call(port, path, payload=None, bearer=None):
    headers = {"Content-Type": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        return json.loads(response.read())


def test_the_full_lifecycle(stack):
    b, port, seen = stack

    # 1. mint a short-lived broker key — it IS the caller's API key now
    status, body = call(port, "/api/v1/keys",
                        {"agent_id": "agent-1", "scopes": ["models:invoke"],
                         "ttl_seconds": 300})
    assert status == 201
    token = body["token"]

    # 2. call through the broker: the upstream sees the REAL key, not the token
    status, body = call(port, "/v1/chat/completions",
                        {"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                        bearer=token)
    assert status == 200 and body["model"] == "m"
    assert seen["auth"] == "Bearer real-key-1"

    # 3. rotate the upstream credential mid-flight: no client-side event
    status, body = call(port, "/api/v1/rotate", {"upstream_key": "real-key-2"})
    assert status == 200 and body["rotated"] is True
    status, body = call(port, "/v1/chat/completions",
                        {"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                        bearer=token)
    assert status == 200
    assert seen["auth"] == "Bearer real-key-2"  # the new key, same broker key

    # 4. revoke mid-life: instant refusal
    usage = get(port, "/api/v1/usage")
    key_id = [r for r in usage if r["agent"] == "agent-1"][0]["key_id"]
    status, body = call(port, "/api/v1/revoke", {"key_id": key_id})
    assert status == 200 and body["revoked"] is True
    status, body = call(port, "/v1/chat/completions",
                        {"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                        bearer=token)
    assert status == 401 and body["error"] == "revoked"

    # 5. attribution: the usage table knows what this key did
    usage = get(port, "/api/v1/usage")
    row = [r for r in usage if r["key_id"] == key_id][0]
    assert row["requests"] == 2 and row["agent"] == "agent-1" and row["revoked"] is True


def test_calls_without_a_broker_key_are_refused(stack):
    b, port, seen = stack
    status, body = call(port, "/v1/chat/completions",
                        {"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 401 and body["error"] == "missing broker key"
