# Key Broker — Architecture

The broker inverts the trust shape: callers stop holding the real credential. They hold short-lived, scoped broker keys; the real upstream key lives only inside the broker and is injected per-request.

```mermaid
flowchart LR
    Caller([Caller<br/>Bearer broker key<br/>scoped, short TTL]) --> Broker

    subgraph Broker["Key Broker"]
        Mint[/"Mint<br/>agent_id + scopes + TTL<br/>→ broker key"\]
        Verify{{"Verify<br/>signature / expiry /<br/>revocation / scope"}}
        Journal[(Journal<br/>key_id, agent, scopes,<br/>fingerprints only)]
        Rotate[/"Rotate<br/>swap upstream credential<br/>no client event"/]
    end

    Broker --> Upstream([Upstream<br/>MaaS / OpenAI-compatible])

    Upstream -- "real credential<br/>injected at seam" --> Broker
    Broker --> Usage[/"GET /api/v1/usage<br/>per-key attribution"/]

    classDef caller fill:#EEF2FF,stroke:#4F46E5;
    classDef broker fill:#1E1B4B,stroke:#1E2761,color:#fff;
    class Caller caller;
    class Broker broker
```

Re-export the image committed at `docs/images/architecture.svg`:

```bash
npx --yes @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg
# or extract the block above to /tmp/mermaid.mmd and render:
# npx @mermaid-js/mermaid-cli -i /tmp/mermaid.mmd -o docs/images/architecture.svg
```

No secret store is required to render — `mermaid-cli` is sufficient. See `docs/images/README.md` for re-export hygiene.

## Honesty rules (the contract this diagram encodes)

Every rule is tested:

* Mint → broker key carries TTL, enforced at verify time; `expiresAt` failure cannot recur — `tests/unit/test_broker.py`
* Use → signature, expiry, revocation, and scope checked; tampered token fails `bad signature` — `tests/unit/test_broker.py`
* Revoke → instant mid-life, beats TTL; unknown key is 404 — `tests/unit/test_broker.py`
* Rotate → `POST /rotate` swaps upstream credential; same broker key continues working, journal records fingerprints only — `tests/unit/test_broker.py`, `tests/integration/test_lifecycle.py`
* Attribution → `GET /api/v1/usage` per broker key; no key or wrong scope is 401 — `tests/integration/test_lifecycle.py`

## Lifecycle: mint → use → revoke → rotate

```
mint    ──▶ a broker key: scoped, short-TTL, signed — it IS the caller's API key
use     ──▶ broker verifies (scope/expiry/revocation), injects the REAL key, forwards
revoke  ──▶ instant, mid-life — the incident response the 90-day cap pretends to be
rotate  ──▶ one Secret change inside the broker; zero client-side rotation events
```
