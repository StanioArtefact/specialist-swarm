import json

import pytest

from tools.anonymizer import Anonymizer, load_mapping, save_mapping
from tools.pii_check import PIIDetected, find_pii
from tools.vault import ConsentRequired, Vault

CV = """John Smith
Senior Data Scientist
Email: john.smith@gmail.com | Tel: 06 12 34 56 78
12 rue de la Paix, 75008 Paris
https://www.linkedin.com/in/john-smith
Born on 12 May 1985

Experience: reduced churn by 12.5% across 50000 users (2019 - 2022).
"""
NAME = ["John Smith"]


def anon(identity=NAME):
    return Anonymizer(identity)


# ------------------------------------------------------------------- redaction

def test_full_cv_is_anonymized_and_clean():
    a = anon()
    out = a.anonymize(CV)
    assert find_pii(out, NAME) == []
    for leaked in ["john", "Smith", "gmail", "06 12", "rue de la Paix", "75008", "linkedin", "1985", "May"]:
        assert leaked.lower() not in out.lower(), leaked


def test_professional_content_is_preserved():
    out = anon().anonymize(CV)
    assert "Senior Data Scientist" in out
    assert "12.5%" in out and "50000 users" in out and "2019 - 2022" in out


@pytest.mark.parametrize(
    "text, placeholder",
    [
        ("mail a.b@gmail.com", "[EMAIL]"),
        ("Tel +33 6 12 34 56 78", "[PHONE]"),
        ("Tel +44 20 7946 0958", "[PHONE]"),
        ("221 Baker Street", "[ADDRESS]"),
        ("75008 Paris", "[ADDRESS]"),
        ("github.com/jsmith", "[URL]"),
        ("1 85 05 78 006 084 36", "[ID]"),
        ("Née le 12 mai 1985", "[BIRTHDATE]"),
        ("Born on 12/05/1985", "[BIRTHDATE]"),
    ],
)
def test_each_kind_gets_its_placeholder(text, placeholder):
    assert placeholder in anon([]).anonymize(text)


def test_birth_date_label_does_not_swallow_following_words():
    out = anon([]).anonymize("Born on 12/05/1985 Data Scientist")
    assert "Data Scientist" in out


def test_name_variants_are_redacted():
    out = anon().anonymize("Smith, John wrote this. JOHN SMITH. Contact John.")
    assert "john" not in out.lower() and "smith" not in out.lower()


def test_token_matching_is_case_sensitive_and_word_bounded():
    out = Anonymizer(["Art Long"]).anonymize("A long-term project at Smithfield Capital")
    assert "long-term" in out and "Smithfield" in out


def test_reserved_example_domains_are_left_alone():
    assert "someone@example.com" in anon([]).anonymize("someone@example.com")


# ------------------------------------------------------------- placeholders

def test_same_value_same_placeholder():
    out = anon([]).anonymize("a@gmail.com and again a@gmail.com")
    assert out == "[EMAIL] and again [EMAIL]"


def test_distinct_values_are_numbered():
    out = anon([]).anonymize("a@gmail.com / b@gmail.com")
    assert out == "[EMAIL] / [EMAIL_2]"


def test_placeholders_are_consistent_across_documents():
    a = anon([])
    first = a.anonymize("a@gmail.com")
    second = a.anonymize("write to a@gmail.com or b@gmail.com")
    assert first == "[EMAIL]" and second == "write to [EMAIL] or [EMAIL_2]"


def test_already_anonymized_text_passes_through():
    assert anon([]).anonymize("[NAME]\n[EMAIL]\nSkills: Python") == "[NAME]\n[EMAIL]\nSkills: Python"


# ----------------------------------------------------------------- restore

def test_restore_roundtrip():
    a = anon()
    out = a.anonymize(CV)
    restored = a.restore(out)
    for original in ["john.smith@gmail.com", "06 12 34 56 78", "linkedin.com/in/john-smith"]:
        assert original in restored


def test_restore_works_after_the_writer_reorders_text():
    a = anon([])
    a.anonymize("a@gmail.com b@gmail.com")
    assert a.restore("[EMAIL_2] then [EMAIL]") == "b@gmail.com then a@gmail.com"


def test_restore_with_many_placeholders_does_not_mix_prefixes():
    a = anon([])
    text = " ".join(f"u{i}@gmail.com" for i in range(11))
    out = a.anonymize(text)
    assert a.restore(out) == text


# ------------------------------------------------------------------- JSON

def test_anonymize_json_recurses_and_keeps_non_strings():
    a = anon(NAME)
    data = {"name": "John Smith", "contact": ["a@gmail.com"], "years": 8, "skills": {"lang": "Python"}}
    out = a.anonymize_json(data)
    assert out["years"] == 8 and out["skills"] == {"lang": "Python"}
    assert "gmail" not in json.dumps(out) and "Smith" not in json.dumps(out)


# --------------------------------------------------------------- safety

def test_repr_never_leaks_values():
    a = anon()
    a.anonymize(CV)
    assert "john" not in repr(a).lower() and "gmail" not in repr(a)


def test_fails_closed_if_something_survives(monkeypatch):
    """If redaction misses an identifier, anonymize() raises instead of returning it."""
    import tools.anonymizer as mod

    monkeypatch.setattr(mod, "_EMAIL", __import__("re").compile(r"(?!)"))  # disable email redaction
    with pytest.raises(PIIDetected):
        Anonymizer([]).anonymize("Contact: a.b@gmail.com")


def test_exception_message_does_not_contain_identifier(monkeypatch):
    import re

    import tools.anonymizer as mod

    monkeypatch.setattr(mod, "_EMAIL", re.compile(r"(?!)"))
    with pytest.raises(PIIDetected) as exc:
        Anonymizer([]).anonymize("Contact: a.b@gmail.com")
    assert "gmail" not in str(exc.value)


# --------------------------------------------------------------- vault

@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path / "vault", key_provider=lambda: bytes(range(32)))
    v.record_consent("cv_parsing")
    return v


def test_mapping_is_stored_encrypted_and_reloadable(vault):
    a = anon()
    a.anonymize(CV)
    item_id = save_mapping(vault, a)

    raw = (vault.dir / f"{item_id}.enc").read_bytes()
    assert b"gmail" not in raw and b"Smith" not in raw

    reloaded = load_mapping(vault, item_id, NAME)
    assert reloaded.restore("[EMAIL]") == "john.smith@gmail.com"
    # a reloaded anonymizer keeps numbering consistent
    assert reloaded.anonymize("john.smith@gmail.com") == "[EMAIL]"


def test_mapping_cannot_be_stored_without_consent(tmp_path):
    v = Vault(tmp_path / "v", key_provider=lambda: bytes(range(32)))
    a = anon()
    a.anonymize(CV)
    with pytest.raises(ConsentRequired):
        save_mapping(v, a)
