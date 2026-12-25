"""Executable skill metadata must be explicit and validated before exposure."""
import json
from pathlib import Path

import pytest

from backend import skill_hub, skill_manifest


def test_checked_in_manifest_declares_runtime_expectations():
    root = Path(__file__).resolve().parents[1]
    raw = json.loads((root / "skills_hub" / "manifest.json").read_text("utf8"))
    entries = {item["id"]: item for item in skill_manifest.validate(raw)}
    html = entries["1688-common-html-report-generator"]
    assert html["entrypoints"] == ["scripts/generate.py"]
    assert html["network"] is True and html["side_effect"] is False
    assert entries["cha88-company-report-skill"]["required_tools"] == [
        "companySearch", "customer_88cha_company_query_data"]


@pytest.mark.parametrize("patch", [
    {"channel": "unknown"},
    {"credentials": ["not a credential"]},
    {"entrypoints": ["../outside.py"]},
    {"entrypoints": ["/absolute.py"]},
    {"network": "yes"},
    {"required_tools": ["bad tool"]},
])
def test_invalid_manifest_fields_fail_closed(patch):
    entry = {"id": "demo", "repo": "demo", **patch}
    with pytest.raises(ValueError):
        skill_manifest.validate({"skills": [entry]})


def test_duplicate_manifest_ids_are_rejected():
    with pytest.raises(ValueError):
        skill_manifest.validate({"skills": [{"id": "demo"}, {"id": "demo"}]})


def test_skill_revision_covers_manifest_and_content_metadata():
    row = next(item for item in skill_hub.scan() if item["id"] == "1688-common-html-report-generator")
    first = skill_hub.revision(row)
    assert first == skill_hub.revision(dict(row))
    changed = dict(row, network=not row["network"])
    assert skill_hub.revision(changed) != first
