# Kill the Long-Lived API Key

Replace standing shared API keys with short-lived, scoped broker keys on Red Hat OpenShift — rotating the upstream credential without a client release.

## Table of Contents

- [Overview](#overview)
- [Detailed description](#detailed-description)
  - [See it in action](#see-it-in-action)
  - [Architecture diagrams](#architecture-diagrams)
- [Requirements](#requirements)
  - [Minimum hardware requirements](#minimum-hardware-requirements)
  - [Minimum software requirements](#minimum-software-requirements)
  - [Required user permissions](#required-user-permissions)
- [Deploy](#deploy)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Validating the deployment](#validating-the-deployment)
  - [Delete](#delete)
- [Repository structure](#repository-structure)
- [References](#references)
- [Technical details](#technical-details)
- [Tags](#tags)

## Overview

Platform teams inherit standing shared API keys: one long-lived credential copied across services, rotation means a client release event, and the key leaks into argv and shell history. This quickstart deploys a key broker on Red Hat OpenShift that inverts the trust shape — callers hold only short-lived, scoped broker keys; the real upstream credential lives only inside the broker and is injected per-request. Rotation becomes a single Secret change with zero client-side events.

## Detailed description

Many organizations move AI and API traffic through a gateway but still distribute the same upstream credential to every consumer. The lab that motivated this broker measured the failures: `expiresAt` not recorded so the stack goes dark on an unknown date, no list endpoint and ambiguous deletes, quota per subscription with no per-key attribution, and rotation that is a client release. A leaked key is a standing permission.

This quickstart deploys a credential broker on Red Hat OpenShift. Callers mint a broker key (`POST /api/v1/keys` with `agent_id`, `scopes`, `ttl_seconds`) — a passport-shaped `id.body.signature` token with HMAC signing — and use it as their API key (`Authorization: Bearer <broker-key>`) against `POST /v1/chat/completions`. The broker verifies signature, expiry, revocation, and scope, injects the real upstream credential, forwards to the approved endpoint, and journals usage per broker key. Operators revoke instantly (`POST /api/v1/revoke`) and rotate the upstream credential (`POST /api/v1/rotate`) without touching clients; platform and security teams query `GET /api/v1/usage` for per-key attribution.

Typical deployment: platform engineers operate the broker, the policy ConfigMap, and the upstream Secret; consuming teams and agents hold only their short-lived broker keys. In a workshop or showroom, the full lifecycle — mint, scoped use, mid-life revoke, TTL expiry, and rotation with no client event — is visible in a few `curl` calls.

### See it in action

Live validation on `rhgaudi3s2` verified the full lifecycle in front of the real MaaS gateway (`docs/evidence/2026-12-19-live-lifecycle.md`):

* **Interactive demo:** After install, the broker Route exposes `POST /api/v1/keys` — mint a 5-minute `models:invoke` key, call `POST /v1/chat/completions` through the broker, and watch `GET /api/v1/usage` attribute per key; revoke mid-life and the same key returns `401 revoked`.
* **API demo (3 min):** `curl` sequence — mint, use, rotate, revoke — is reproducible with [Validating the deployment](#validating-the-deployment).
* **Walkthrough:** [Architecture & workflow](docs/ARCHITECTURE.md) describes the mint → use → revoke → rotate flow.

### Architecture diagrams

![Broker keys flow from callers through the broker to the upstream model service; the broker verifies scope/expiry/revocation and injects the real credential at the seam](docs/images/architecture.svg)

*Architecture: callers → broker (mint/verify/revoke/rotate, policy.yaml, journal) → upstream model service. The broker injects the real credential at the seam and exposes per-key usage. Upstream may be Red Hat OpenShift AI, MaaS, or another OpenAI-compatible endpoint (customer choice).*

Diagram source: `docs/ARCHITECTURE.md`'s `flowchart LR` (Caller → Broker → Upstream, mint → verify → journal → rotate). Re-export with `npx @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg`.

## Requirements

### Minimum hardware requirements

**Application (broker):**

* CPU: 100m request / 500m limit
* Memory: 128Mi request / 256Mi limit
* No GPU required
* Minimal persistent storage (optional journal file, < 100 MiB for typical workloads)

**Upstream:** bring at least one OpenAI-compatible endpoint (e.g., vLLM, TGI, or Red Hat OpenShift AI-served model / MaaS). Do not deploy a model as part of this quickstart unless you intentionally want a self-contained demo.

### Minimum software requirements

* Red Hat OpenShift 4.14 or later (tested: 4.16+)
* `oc` CLI 4.14+ (authenticated to your cluster)
* `helm` CLI 3.12+
* Python 3.11+ on the workstation for local validation (`make test-all`)

### Required user permissions

This quickstart is deployable by **regular project users with standard permissions** — no cluster-admin access required.

Sufficient permissions:

* Create a project/namespace on the target cluster
* Create Deployments, Services, Routes, Secrets, and ConfigMaps inside that namespace
* Deploy Helm charts to that namespace

No `ClusterRole` or cluster-scoped creation is needed by the chart.

## Deploy

### Prerequisites

Before deploying, ensure you have:

* Access to a Red Hat OpenShift cluster (meet [Minimum software requirements](#minimum-software-requirements))
* `oc` and `helm` CLIs installed and `oc` logged in (`oc whoami` succeeds)
* A reachable OpenAI-compatible upstream endpoint and, if private, its API key
* Network egress from the broker pod to your upstream endpoint

### Installation

1. Clone the repository:

   ```bash
   git clone https://github.com/jkershawrh/key-broker-quickstart.git
   cd key-broker-quickstart
   ```

2. Create a new project:

   ```bash
   PROJECT="key-broker-demo"
   oc new-project ${PROJECT}
   ```

3. Create secrets for the upstream credential and the broker signing key (the broker injects the upstream key at request time and never logs it):

   ```bash
   oc create secret generic broker-upstream \
     --from-literal=api-key="YOUR_UPSTREAM_KEY"

   oc create secret generic broker-signing \
     --from-literal=signing-key="$(openssl rand -hex 24)"
   ```

4. Install with Helm:

   ```bash
   helm install broker ./chart --namespace ${PROJECT} \
     --set upstream.secretName=broker-upstream \
     --set upstream.key=api-key \
     --set upstream.endpoint=YOUR_UPSTREAM_BASE_URL \
     --set broker.signingKey.secretName=broker-signing \
     --set broker.signingKey.key=signing-key
   ```

   > `upstream.endpoint` must be the base URL (e.g., `https://my-model.example.com`), **without** trailing `/v1/chat/completions`.

   For gateway path-mode (`/ai-models/<model>/` routing), add `--set broker.pathMode=gateway`.

5. Wait for rollout:

   ```bash
   oc rollout status deploy/broker -n ${PROJECT} --timeout=180s
   ```

#### Testing upstream access (before deploying)

Verify your endpoint is reachable **before** installing the chart:

```bash
oc run test-upstream --rm -it --restart=Never \
  --image=registry.access.redhat.com/ubi9/ubi-minimal:latest \
  -- /bin/sh -c 'curl -sf --max-time 10 \
    -H "Authorization: Bearer YOUR_UPSTREAM_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\": \"YOUR_MODEL_NAME\", \"messages\": [{\"role\": \"user\", \"content\": \"Say hello in one word.\"}], \"max_tokens\": 10}" \
    "YOUR_UPSTREAM_BASE_URL/v1/chat/completions" && echo SUCCESS || echo FAILED'
```

### Validating the deployment

1. Check pods:

   ```bash
   oc get pods -n ${PROJECT}
   # expect: broker-... 1/1 Running
   ```

2. Get the broker URL (OpenShift Route, edge TLS):

   ```bash
   BROKER_URL="https://$(oc get route broker -n ${PROJECT} -o jsonpath='{.spec.host}')"
   echo "${BROKER_URL}"
   ```

3. Mint, use, and verify per-key attribution:

   ```bash
   # Mint a 5-minute scoped broker key
   curl -sf -H 'Content-Type: application/json' \
     -d '{"agent_id":"agent-1","scopes":["models:invoke"],"ttl_seconds":300}' \
     "${BROKER_URL}/api/v1/keys" | jq .

   # Use it as the API key (broker injects the real credential)
   TOKEN="<broker-token-from-above>"
   curl -sf -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' \
     -d '{"model":"YOUR_MODEL_NAME","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32}' \
     "${BROKER_URL}/v1/chat/completions" | jq .

   # Per-key usage (the attribution the upstream never provided)
   curl -sf "${BROKER_URL}/api/v1/usage" | jq .
   ```

   Expected: `201` on mint, normal OpenAI chat-completions response through the broker, and `/api/v1/usage` reflecting the broker key's request count.

4. (Optional) Exercise revoke, expiry, and rotate:

   ```bash
   # Revoke mid-life — instant incident response
   curl -sf -H 'Content-Type: application/json' \
     -d '{"key_id":"bk-..."}' "${BROKER_URL}/api/v1/revoke" | jq .

   # Rotate upstream — no client notices
   curl -sf -H 'Content-Type: application/json' \
     -d '{"upstream_key":"NEW_UPSTREAM_KEY"}' "${BROKER_URL}/api/v1/rotate" | jq .
   ```

### Delete

Remove the deployment and, optionally, its project:

```bash
helm uninstall broker --namespace ${PROJECT}
oc delete project ${PROJECT}  # if you created it for this demo
```

Manually created `broker-upstream` and `broker-signing` secrets are removed with the project. No cluster-scoped resources remain (the chart creates none).

## Repository structure

```
.
├── chart/                    # Helm chart
│   ├── Chart.yaml            # Chart metadata + appVersion
│   ├── values.yaml           # Upstream endpoint, policy, resource defaults
│   └── templates/            # Deployment, Service, Route, ConfigMap, helpers
├── contracts/                # OpenAPI contract(s) for the broker surface
│   └── openapi/
├── docs/
│   ├── images/               # Architecture diagrams (keep < 200 KiB each)
│   │   └── architecture.svg  # Re-export via mermaid-cli when diagram changes
│   ├── ARCHITECTURE.md       # Broker internals (mint→use→revoke→rotate)
│   ├── ATTRIBUTION.md        # Provenance and licensing notes
│   └── evidence/             # Live-validation bundles
├── src/
│   ├── broker.py             # The broker — mint/verify/revoke/rotate + forward
│   ├── policy.yaml           # Scope catalog and recommended TTLs
│   └── requirements.txt
└── tests/                    # Five-stage validation matrix (CDD→publication, red/green)
```

## References

* [Red Hat OpenShift — Routes](https://docs.redhat.com/en/documentation/openshift_container_platform/4.16/html/networking/routes)
* [OpenAI Chat Completions reference](https://platform.openai.com/docs/api-reference/chat) — the contract the broker forwards
* [agent-passport-quickstart](https://github.com/jkershawrh/agent-passport-quickstart) — passport-shaped token with scoped TTL and revocation
* [Praxis AI Gateway](https://github.com/rh-ai-quickstart/ai-gateway-for-model-access) — related governed-routing work in this org

## Technical details

The broker's behavior is the contract in `src/policy.yaml` plus four lifecycle rules (tested):

* **Mint** — `POST /api/v1/keys` mints a broker key with `agent_id`, `scopes`, `ttl_seconds`; the key carries expiry enforced at every verify.
* **Use** — `POST /v1/chat/completions` verifies signature/expiry/revocation/scope, injects the real credential, forwards, and journals per-key usage.
* **Revoke** — `POST /api/v1/revoke` is instant mid-life; revoked keys return `401 revoked` and are journaled.
* **Rotate** — `POST /api/v1/rotate` swaps the upstream credential; existing broker keys continue working with zero client events; journal records fingerprints only.

Honesty rules (tested and part of the grade): the mint/rotate surface is unauthenticated in this quickstart and must be gated at ingress; broker keys are bearer tokens (possession is authorization); HMAC is symmetric so signing-key holders can mint.

Evidence-driven quality model: `tests/validation_matrix.yaml` → `tests/claim_registry.yaml` → BDD scenarios → unit/integration tests, exercised as red/green per `docs/ARCHITECTURE.md`.

## What this does not claim

The validation follows the same honesty rules the broker enforces. Each rule is tested and part of the factory's grade:

* The mint/rotate surface **does not** authenticate callers — gate those endpoints at your ingress (OAuth proxy, network policy) before any real deployment.
* The broker **does not** remove the single-point-of-trust: it holds the real key, and its compromise is total until rotation. That is the trade: N clients holding a long-lived key became 1 holder, rotatable in seconds.
* Broker keys **do not** resist replay by possession alone — they are bearer tokens until bound to a channel; HMAC is symmetric so key holders can mint.

See `tests/claim_registry.yaml` for the full honesty matrix.

## The contract

The broker's environment is its contract with its operator. Every expected key must be set either in the Helm `values.yaml` or as an environment variable:

| Env var | Meaning |
|---|---|
| `BROKER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `BROKER_SIGNING_KEY` | HMAC key for broker keys; minting fails closed without it |
| `BROKER_UPSTREAM_URL` | upstream base URL (no trailing `/v1`, e.g. `https://model:8000`) |
| `BROKER_UPSTREAM_KEY` | upstream credential, injected per-request, never logged or returned |
| `BROKER_PATH_MODE` | `gateway` when upstream routes by `/ai-models/<model>/` path |
| `BROKER_CONFIG` | policy YAML path, default `/etc/key-broker/policy.yaml` |
| `BROKER_JOURNAL` | JSONL journal append path (empty = in-memory only) |

Values are never baked into the image; see [Validating the deployment](#validating-the-deployment) for the secret wiring.

## Tags

* **Title:** Kill the Long-Lived API Key
* **Description:** Deploy a credential broker on Red Hat OpenShift that replaces standing shared keys with short-lived scoped tokens and zero-client rotation
* **Industry:** Cross-industry
* **Product:** Red Hat OpenShift
* **Use case:** Security — Credential Lifecycle & Rotation
* **Partner:** N/A

---

### Attribution & maintenance plan

* **Attribution:** This implementation adapts the **key-lifecycle failure evidence** from the `praxis-lab` Praxis AI Gateway lab and the **passport-shaped token machinery** from `agent-passport-quickstart` (HMAC `id.body.signature` with scoped TTL and revocation). The broker design and credential-injection seam are original to this repo; see `docs/ATTRIBUTION.md`.
* **Maintenance plan:** Owned by the praxis-lab factory contributors under `jkershawrh/praxis-lab`'s maintainers. The chart's `appVersion` tracks the broker image; upstream compatibility is validated against MaaS/OpenAI-compatible endpoints in `docs/ARCHITECTURE.md`. Issues and PRs welcome; releases follow `CHANGELOG.md` when present.

> **Status:** `work-in-progress` — not yet submitted to the AI Quickstart Catalog. See `docs/ATTRIBUTION.md` for contributor attributions; `docs/images/architecture.svg` is mermaid-rendered from `docs/ARCHITECTURE.md`.
