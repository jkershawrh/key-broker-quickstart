"""Publication gate — RED on the skeleton, forcing conformance.

These fail until the README and structure match the archetype. That is
intentional: a quickstart earns green, it does not start green.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README_TEXT = (ROOT / "README.md").read_text() if (ROOT / "README.md").exists() else ""


def test_readme_states_what_it_does_not_claim():
    assert "does not" in README_TEXT.lower(), (
        "README must state its limits — replace the placeholder with at least "
        "one honest unmeasured claim or scope boundary"
    )


def test_readme_documents_env_contract():
    assert "| env var |" in README_TEXT.lower() or "| env var | meaning |" in README_TEXT.lower(), (
        "README must document the environment contract as a table"
    )


def test_readme_has_no_credential():
    assert "sk-" not in README_TEXT
    assert not re.search(r"https?://[^\s/]*:[^\s/]*@", README_TEXT)


def test_no_backend_url_in_source():
    for area in ("src", "chart"):
        base = ROOT / area
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in (".yaml", ".yml"):
                text = path.read_text()
                # Allow maintainer URLs and Kubernetes appProtocols; flag only hardcoded model endpoints
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("#") or "maintainers:" in stripped or "appProtocol:" in stripped:
                        continue
                    if "model" in stripped.lower() and "http" in stripped.lower():
                        assert False, f"{path}: hardcoded backend URL in model config — use env vars"
