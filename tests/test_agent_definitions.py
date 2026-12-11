"""Static checks on agent definitions and skill mapping. No API call."""

import re
from pathlib import Path

import create_coordinator
import create_specialists
from tools import upload_skills

ROOT = Path(__file__).resolve().parents[1]
KEYS = {"scout", "evaluator", "sorter", "investigator", "writer", "critic"}


def test_six_specialists_with_expected_keys():
    keys = [s["key"] for s in create_specialists.SPECIALISTS]
    assert set(keys) == KEYS and len(keys) == len(set(keys))


def test_every_specialist_shares_the_common_rules():
    for s in create_specialists.SPECIALISTS:
        assert create_specialists.COMMON_RULES in s["system"]
        assert "never send" in s["system"].lower()


def test_skill_mapping_points_to_existing_skills_and_specialists():
    for skill, specialist in upload_skills.SKILL_TO_SPECIALIST.items():
        assert (ROOT / "skills" / skill / "SKILL.md").exists(), skill
        assert specialist in KEYS


def test_every_skill_has_frontmatter_matching_its_directory():
    for skill_md in (ROOT / "skills").glob("*/SKILL.md"):
        text = skill_md.read_text()
        m = re.match(r"---\nname: (.+)\ndescription: .+\n---\n", text)
        assert m, skill_md
        assert m.group(1) == skill_md.parent.name


def test_all_skills_are_mapped():
    on_disk = {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")}
    assert on_disk == set(upload_skills.SKILL_TO_SPECIALIST)


def test_coordinator_forbids_sending_and_runs_one_phase_at_a_time():
    s = create_coordinator.COORDINATOR_SYSTEM
    assert "never send" in s.lower() and "STOP" in s
    for phase in ("collect", "evaluate", "sort", "investigate", "write", "critique"):
        assert f"`{phase}`" in s


def test_coordinator_requires_validated_master_cv_for_scoring():
    assert "validated by the user" in create_coordinator.COORDINATOR_SYSTEM


def test_sorter_cannot_reintroduce_eliminated_postings():
    sorter = next(s for s in create_specialists.SPECIALISTS if s["key"] == "sorter")
    assert "Never add back" in sorter["system"]
