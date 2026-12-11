"""Drives the real UI headlessly in Demo mode (no network, temp home, fake keychain key)."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import tools.vault as vault_mod

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")


@pytest.fixture
def at(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_SWARM_HOME", str(tmp_path))
    monkeypatch.setattr(vault_mod, "keyring_key_provider", lambda: bytes(range(32)))
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    return app


def button(at, key):
    return next(b for b in at.button if b.key == key)


def go_to_validated_cv(at):
    next(b for b in at.button if b.label == "Save criteria").click().run()
    button(at, "load_sample").click().run()
    at.checkbox(key="cv_consent").check().run()
    button(at, "cv_go").click().run()
    button(at, "cv_validate").click().run()


def test_renders_without_error(at):
    assert not at.exception


def test_cv_is_not_read_without_consent(at):
    next(b for b in at.button if b.label == "Save criteria").click().run()
    button(at, "load_sample").click().run()
    button(at, "cv_go").click().run()
    assert any("explicit consent" in e.value for e in at.error)
    assert at.session_state["anonymized"] is None


def test_full_flow_demo(at, tmp_path):
    go_to_validated_cv(at)
    assert "[NAME]" in at.session_state["anonymized"] and "Jane" not in at.session_state["anonymized"]
    button(at, "search_go").click().run()
    assert at.session_state["pipe"].digest
    oid = at.session_state["pipe"].digest[0]["offer_id"]
    button(at, f"prep_{oid}").click().run()
    assert oid in at.session_state["pipe"].applications

    # without confirmation the choice is refused
    button(at, f"choose_{oid}").click().run()
    assert any("read the change table" in e.value for e in at.error)
    at.checkbox(key=f"conf_{oid}").check().run()
    at.radio(key=f"pick_{oid}").set_value("A").run()
    button(at, f"choose_{oid}").click().run()
    assert "Jane Doe" in at.session_state["deliverables"][oid]["cv"]
    assert not at.exception


def test_blocked_version_requires_override_in_ui(at):
    go_to_validated_cv(at)
    button(at, "search_go").click().run()
    pipe = at.session_state["pipe"]
    oid = next(d["offer_id"] for d in pipe.digest if d["offer_id"] == "demo:1")
    button(at, f"prep_{oid}").click().run()
    at.radio(key=f"pick_{oid}").set_value("C").run()
    at.checkbox(key=f"conf_{oid}").check().run()
    button(at, f"choose_{oid}").click().run()
    assert any("blocking" in e.value.lower() for e in at.error)
    at.checkbox(key=f"ovr_{oid}").check().run()
    button(at, f"choose_{oid}").click().run()
    assert oid in at.session_state["deliverables"]


def test_delete_all_data(at, tmp_path):
    key = lambda: bytes(range(32))
    go_to_validated_cv(at)
    assert vault_mod.Vault(tmp_path / ".vault", key_provider=key).list()
    assert (tmp_path / "criteria.json").exists()
    next(b for b in at.button if b.label == "Delete all my data").click().run()
    assert vault_mod.Vault(tmp_path / ".vault", key_provider=key).list() == []
    assert not (tmp_path / "criteria.json").exists()
