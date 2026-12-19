"""Contract test stub — implement against contracts/openapi/key-broker-quickstart.yaml."""

from pathlib import Path

import yaml

CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "contracts" / "openapi" / "key-broker-quickstart.yaml"
)


def test_openapi_loads():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    assert contract["openapi"].startswith("3.")


def test_contract_declares_trust_boundary_and_reasons():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    rotate = contract["paths"]["/api/v1/rotate"]["post"]
    assert "trust boundary" in rotate["description"].lower()
    verify = contract["paths"]["/v1/chat/completions"]["post"]["responses"]["401"]["description"]
    for reason in ("expired", "revoked", "scope", "bad signature"):
        assert reason in verify
