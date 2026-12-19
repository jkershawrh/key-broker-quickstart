# deploy/ — committed manifests from the live-validated deployment

These manifests are the sanitized form of the deployment that was live-validated
on the OpenShift lab cluster. They contain no image digests, no secret values,
and no hardcoded lab namespace.

## Prerequisites

- Build the image from this repo (`docker build -t key-broker .`) and push
  it to a registry your cluster can pull from.
- **Pin by digest for any real deployment** — the digest used in live validation
  is recorded in `docs/evidence/2026-12-19-live-lifecycle.md`
  (`sha256:009a4761…`).
- Create the signing-key Secret before applying (never commit real values):

```sh
oc create secret generic key-broker-signing \
  --from-literal=BROKER_SIGNING_KEY="$(openssl rand -hex 24)" -n <your-namespace>
```

- An upstream credential Secret named `maas-api-key` with key `MAAS_API_KEY`.
  This reference is **lab-specific** (the lab's MaaS credential) — point
  `BROKER_UPSTREAM_KEY`'s `secretKeyRef` at your own upstream Secret.
- The `openshift-service-ca.crt` ConfigMap (OpenShift service CA bundle) must
  exist in the target namespace.
- The `BROKER_UPSTREAM_URL` baked into `deployment.yaml` is the lab's MaaS
  gateway — parameterize it for your own upstream endpoint.

## Env / secret contract (from the main README)

| Env var | Meaning |
|---|---|
| `BROKER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `BROKER_SIGNING_KEY` | HMAC key for broker keys; minting fails closed without it |
| `BROKER_UPSTREAM_URL` | the endpoint the real credential unlocks |
| `BROKER_UPSTREAM_KEY` | the real credential — exists only here, never returned or logged |
| `BROKER_PATH_MODE` | `gateway` when the upstream routes by `/ai-models/<model>/` path |
| `BROKER_CONFIG` / `BROKER_JOURNAL` | policy YAML / JSONL journal append |

## Apply

```sh
oc apply -k deploy/ -n <your-namespace>
# or, to have kustomize set the namespace:
# uncomment `namespace:` in kustomization.yaml, then:
# oc apply -k deploy/
```

## Live-validation evidence

See `docs/evidence/2026-12-19-live-lifecycle.md` for the full validation
record, including the image digest used.
