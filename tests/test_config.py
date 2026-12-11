import pytest

from tools.config import ConfigError, Criteria, collect_interactive


def make(**kw):
    base = dict(roles=["Data Scientist"], seniority="senior", locations=["Paris"])
    return Criteria(**{**base, **kw})


def test_defaults():
    c = make().validate()
    assert c.max_dossiers == 10 and c.min_score == 70 and c.max_age_days == 30
    assert c.jobspy_enabled is False


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "criteria.json"
    c = make(min_salary_eur=55000, excluded_employers=["Acme"])
    c.save(p)
    assert Criteria.load(p) == c


def test_load_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        Criteria.load(tmp_path / "nope.json")


def test_load_ignores_unknown_keys(tmp_path):
    p = tmp_path / "c.json"
    make().save(p)
    p.write_text(p.read_text().rstrip("}\n") + ', "unknown": 1}')
    assert Criteria.load(p).roles == ["Data Scientist"]


@pytest.mark.parametrize(
    "kw",
    [
        dict(roles=[]),
        dict(seniority="dieu"),
        dict(locations=[], remote_ok=False),
        dict(contract_types=["CDI", "volunteering"]),
        dict(contract_types=[]),
        dict(min_salary_eur=-1),
        dict(max_dossiers=0),
        dict(max_dossiers=51),
        dict(min_score=101),
        dict(max_age_days=0),
    ],
)
def test_validation_errors(kw):
    with pytest.raises(ConfigError):
        make(**kw).validate()


def scripted(answers):
    it = iter(answers)
    return lambda _prompt: next(it)


def test_interactive_collection():
    answers = [
        "Data Scientist, ML Engineer",  # roles
        "senior",
        "Paris, Lyon",
        "",                              # remote work -> default yes
        "Ile-de-France",
        "CDI",
        "60000",
        "health",
        "defense",
        "Acme",
        "on-call duty",
        "French, English",
        "5",
        "",                              # JobSpy -> no
    ]
    c = collect_interactive(ask=scripted(answers), say=lambda _m: None)
    assert c.roles == ["Data Scientist", "ML Engineer"]
    assert c.locations == ["Paris", "Lyon"]
    assert c.min_salary_eur == 60000 and c.max_dossiers == 5
    assert c.excluded_employers == ["Acme"]
    assert c.jobspy_enabled is False


def test_jobspy_requires_explicit_yes():
    answers = ["DS", "senior", "Paris", "", "", "", "", "", "", "", "", "", "", "yes"]
    c = collect_interactive(ask=scripted(answers), say=lambda _m: None)
    assert c.jobspy_enabled is True


def test_interactive_rejects_invalid_input():
    answers = ["", "senior", "Paris"] + [""] * 11  # no role
    with pytest.raises(ConfigError):
        collect_interactive(ask=scripted(answers), say=lambda _m: None)
