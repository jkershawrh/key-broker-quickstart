# Live lifecycle validation in front of the MaaS gateway, 2026-12-19

The key broker was deployed into `qs-factory` on `rhgaudi3s2`
(`sha256:009a4761…`) **in front of the real MaaS gateway** — the same
standing shared key that motivated the component now lives only inside
the broker. This records the live lifecycle run.

No credential appears in this file. The signing key was generated at
deploy time into a Secret; the upstream key is injected at the seam and
never returned or journaled (the journal carries a 12-hex fingerprint).

## The full lifecycle, live

| Step | Result |
|---|---|
| Mint a 5-minute broker key for `agent-1` | `201`, token shown once |
| Call through the broker (`qwen3-14b-maas`) | `200` — the model answered; the real credential was injected at the seam |
| Call with **no** broker key | `401` — the shared-key exposure is closed |
| Call with a `telemetry:read`-scoped key | `401 scope` |
| Revoke `agent-1`'s key mid-life | `{"revoked": true}`, subsequent call `401 revoked` |
| Mint a 3-second key, wait 5 s | `401 expired` — the TTL enforced, not hoped for |
| Rotate the upstream credential (same value) | `{"rotated": true, "old_fingerprint": "6687bbdd8c08"}` — calls continue working on the same broker key |
| `/api/v1/usage` | per-key attribution: agent, scopes, request count, revoked state |

The journal carries fingerprints, never keys (verified by grep).

## What this establishes

- Every lifecycle claim in the registry holds against the real gateway:
  minted TTL enforced at verify time, instant mid-life revocation, scope
  refusal, per-key attribution, rotation with zero client-side events.
- The standing-shared-key failure mode is structurally closed for any
  caller moved behind the broker: there is no long-lived key for a caller
  to leak — only its own 5-minute, single-scope token.
- The rotation mechanism works live. A **two-key rotation** (mint a new
  MaaS key, rotate to it, retire the old) was deliberately NOT exercised
  against the live tenant — that is the operational procedure this
  component enables, and it belongs in the adoption runbook, not in a
  validation footnote.

## What this does not establish

- **The admin surface is still unauthenticated.** In `qs-factory` it is
  reachable only in-namespace; in any real deployment it must sit behind
  an authenticating proxy (the lab's OAuth-proxy pattern) and a
  NetworkPolicy. This is the component's stated trust boundary.
- **Single-replica state**: the revocation list and usage table are
  process-local. Production needs either shared state or TTLs short
  enough that revocation propagation lag is bounded — a design decision,
  not a default.
- **Overhead baseline**: not measured for the broker's hot path
  (verify + inject + forward). The sibling meter measured its own
  overhead below the paired method's resolution; the broker's is expected
  similar but must be measured before any claim.

## Motivation of record

A recent RHDP GCP incident involved an exposed API key. The broker is the
mitigation class for exactly that failure: short-lived scoped keys at the
caller, one rotatable holder of the real credential, per-key attribution,
and a journal that cannot leak what it audits. The path from this
quickstart to RHDP production (including cloud environments) is:
live-lab validation (this file) → Launchpad catalog intake with the
admin-gating and shared-state blockers declared → certification seats →
deployment profile per environment.
