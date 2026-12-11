import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.pii_check import PIIDetected, assert_no_pii, find_pii

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "check_pii.py"


def kinds(text, identity=()):
    return {f.kind for f in find_pii(text, identity)}


# ---------------------------------------------------------------- detection

@pytest.mark.parametrize(
    "text, kind",
    [
        ("Contact: john.smith@gmail.com", "email"),
        ("Tel: 06 12 34 56 78", "phone"),
        ("Tel: 06.12.34.56.78", "phone"),
        ("Tel: +33 6 12 34 56 78", "phone"),
        ("Phone: +44 20 7946 0958", "phone"),
        ("12 rue de la Paix", "address"),
        ("221 baker street", "address"),
        ("75008 Paris", "address"),
        ("https://www.linkedin.com/in/john-smith", "profile_url"),
        ("github.com/jsmith", "profile_url"),
        ("1 85 05 78 006 084 36", "national_id"),
        ("Born on 12/05/1985", "birth_date"),
        ("Née le 12 mai 1985", "birth_date"),
        ("Date de naissance : 12/05/1985", "birth_date"),
    ],
)
def test_detects_identifier(text, kind):
    assert kind in kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "[NAME]\n[EMAIL] | [PHONE]\n[ADDRESS]",
        "Contact: someone@example.com",
        "Data Scientist, 2019 - 2022, Paris",
        "Reduced churn by 12.5% across 50000 users",
        "Processed 75000 Euros of invoices",
        "Led a team of 8 engineers, budget 1200000 EUR",
        "Built pipelines with Python 3.13, SQL and dbt",
    ],
)
def test_does_not_flag_clean_text(text):
    assert find_pii(text) == []


def test_known_identity_is_detected_case_insensitively():
    assert "known_identity" in kinds("Resume of john SMITH", ["John Smith"])


def test_known_identity_is_word_bounded():
    assert find_pii("Smithfield Capital", ["Smith"]) == []


def test_findings_report_line_numbers():
    findings = find_pii("clean line\nmail me: a.b@gmail.com\nclean", [])
    assert [(f.kind, f.line) for f in findings] == [("email", 2)]


def test_findings_never_contain_the_matched_text():
    findings = find_pii("john.smith@gmail.com")
    assert "john" not in repr(findings)


# --------------------------------------------------------------------- gate

def test_assert_no_pii_raises_without_leaking():
    with pytest.raises(PIIDetected) as exc:
        assert_no_pii("Reach me at john.smith@gmail.com")
    assert "john" not in str(exc.value) and "email" in str(exc.value)


def test_assert_no_pii_passes_on_anonymized_cv():
    assert_no_pii("[NAME]\nSenior Data Scientist\n[EMAIL]\nSkills: Python, SQL")


# --------------------------------------------------------------------- hook

def run_hook(tool_input, tool_name="Write", env_extra=None):
    import os

    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT), **(env_extra or {})}
    payload = {"tool_name": tool_name, "tool_input": tool_input}
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), text=True,
        capture_output=True, env=env,
    )


def test_hook_blocks_pii_in_outputs():
    r = run_hook({"file_path": str(ROOT / "outputs" / "application.md"),
                  "content": "Name\nmail: john.smith@gmail.com"})
    assert r.returncode == 2
    assert "email (line 2)" in r.stderr and "john" not in r.stderr


def test_hook_blocks_pii_in_cv_named_file():
    r = run_hook({"file_path": str(ROOT / "master_cv.md"), "content": "Tel 06 12 34 56 78"})
    assert r.returncode == 2


def test_hook_checks_edit_new_string():
    r = run_hook({"file_path": str(ROOT / "outputs" / "x.md"), "old_string": "a",
                  "new_string": "linkedin.com/in/jsmith"}, tool_name="Edit")
    assert r.returncode == 2


def test_hook_allows_anonymized_content():
    r = run_hook({"file_path": str(ROOT / "outputs" / "application.md"),
                  "content": "[NAME]\n[EMAIL]\nSenior Data Scientist"})
    assert r.returncode == 0


@pytest.mark.parametrize("path", ["tests/test_x.py", "skills/cv-tailoring/SKILL.md", "README.md", "config.py"])
def test_hook_ignores_out_of_scope_paths(path):
    r = run_hook({"file_path": str(ROOT / path), "content": "john.smith@gmail.com"})
    assert r.returncode == 0


def test_hook_blocks_known_identity_from_env():
    r = run_hook({"file_path": str(ROOT / "outputs" / "a.md"), "content": "Resume of John Smith"},
                 env_extra={"JOB_SWARM_KNOWN_IDENTITY": "John Smith"})
    assert r.returncode == 2


def test_hook_does_not_block_on_garbage_payload():
    import os
    r = subprocess.run([sys.executable, str(HOOK)], input="not json", text=True,
                       capture_output=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)})
    assert r.returncode == 0
