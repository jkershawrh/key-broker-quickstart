# Kill the Long-Lived API Key
> ✅ Published on [docs.redhat.com/learn/ai-quickstarts](https://www.docs.redhat.com/learn/ai-quickstarts) — part of the **Red Hat AI Quickstart** catalog. Source: `rhpds/showroom` via `ai-quickstart-pub`.

Every measured API-key failure from the source lab, fixed by one inversion
of the trust shape: **callers stop holding the real credential**.

| The failure we measured | The broker's answer |
|---|---|
| `expiresAt` not recorded at mint; the stack goes dark on an unknown date | broker keys carry a minted TTL, enforced at verify time, every time |
| no list endpoint; deletes return ambiguous 404s | every key has a record from birth; revocation is explicit and journaled |
| a standing shared key — "a shared password with better logging" | keys are scoped and per-agent; leaking one leaks one agent's scope, briefly |
| rotation is a client release event | `POST /rotate` swaps the upstream credential; **no client notices** |
| quota per subscription, never per key | `/api/v1/usage` attributes every request to its broker key |
| keys leak into argv and shell history | the real key exists only inside the broker; callers hold hour-long tokens |

```
mint    ──▶ a broker key: scoped, short-TTL, signed — it IS the caller's API key
use     ──▶ broker verifies (scope/expiry/revocation), injects the REAL key, forwards
revoke  ──▶ instant, mid-life — the incident response the 90-day cap pretends to be
rotate  ──▶ one Secret change inside the broker; zero client-side rotation events
```

## Run it

```sh
python3 -m pip install pyyaml pytest
make test-all                                     # the five-stage matrix
BROKER_SIGNING_KEY=$(openssl rand -hex 24) \
BROKER_UPSTREAM_URL=https://your-openai-compatible-endpoint \
BROKER_UPSTREAM_KEY=the-real-credential \
BROKER_CONFIG=src/policy.yaml \
python3 src/broker.py
# mint, call, rotate, revoke:
curl -s localhost:8080/api/v1/keys -H 'Content-Type: application/json' \
  -d '{"agent_id":"agent-1","scopes":["models:invoke"],"ttl_seconds":300}' | jq .
```

## The contract

| Env var | Meaning |
|---|---|
| `BROKER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `BROKER_SIGNING_KEY` | HMAC key for broker keys; minting fails closed without it |
| `BROKER_UPSTREAM_URL` | the endpoint the real credential unlocks |
| `BROKER_UPSTREAM_KEY` | the real credential — exists only here, never returned or logged |
| `BROKER_PATH_MODE` | `gateway` when the upstream routes by `/ai-models/<model>/` path |
| `BROKER_CONFIG` / `BROKER_JOURNAL` | policy YAML / JSONL journal append |

## What this does not claim

- **The mint/rotate surface is unauthenticated.** This quickstart does not
  build admin authentication — gate those endpoints at your ingress (OAuth
  proxy, network policy) before any real deployment. The contract marks
  them as the trust boundary.
- **The broker is a single point of trust.** It holds the real key; its
  compromise is total until the key rotates. That is the trade: N clients
  holding a long-lived key became 1 holder, rotatable in seconds.
- **Broker keys are bearer tokens** — possession is authorization until
  bound to a channel. And HMAC is symmetric: key-holders can mint (see the
  agent-passport quickstart's stated limit; the same applies here).

## Evidence

- [validation matrix](tests/validation_matrix.yaml)
- [claim registry](tests/claim_registry.yaml)

Provenance: the lifecycle failures are the source lab's own measured record
(`praxis-lab`, `demo/install/factory/README.md` — the key-expiry and
shared-key findings). The token machinery follows
[agent-passport-quickstart]; the credential-injection seam follows the
[semantic-routing] and [token-cost] quickstarts.

[agent-passport-quickstart]: https://github.com/jkershawrh/agent-passport-quickstart
[semantic-routing]: https://github.com/jkershawrh/semantic-routing-quickstart
[token-cost]: https://github.com/jkershawrh/token-cost-accounting-quickstart

Licensed under the [Apache License 2.0](LICENSE).