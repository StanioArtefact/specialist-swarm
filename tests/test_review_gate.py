import pytest

from tools.review_gate import ReviewError, choose_version, format_changes_table

CHANGE = {"location": "Exp 1", "before": "Built models", "after": "Built [[forecasting]] models", "type": "keyword"}


def app(**overrides):
    base = {
        "offer_id": "o1",
        "versions": {
            "A": {"cv": "cvA", "changes": [CHANGE]},
            "B": {"cv": "cvB", "changes": []},
            "C": {"cv": "cvC", "changes": [CHANGE]},
        },
        "questions_for_user": ["What is your notice period?"],
        "watch_points": ["Posting asks for Kubernetes: not in master CV"],
        "critic": {},
    }
    base.update(overrides)
    return base


def run(application, answers):
    it = iter(answers)
    out = []
    result = choose_version(application, ask=lambda _p: next(it), say=out.append)
    return result, "\n".join(out)


def test_tables_and_risks_are_shown_before_any_question_is_asked():
    """The first ask() must come after everything was displayed."""
    shown_before_ask = []
    out = []

    def ask(_prompt):
        shown_before_ask.append("\n".join(out))
        return "skip"

    choose_version(app(), ask=ask, say=out.append)
    first = shown_before_ask[0]
    for lbl in "ABC":
        assert f"Version {lbl}: changes" in first
    assert "notice period" in first and "Kubernetes" in first


def test_risks_are_displayed_before_tables():
    _, text = run(app(), ["skip"])
    assert text.index("Questions for you") < text.index("Version A: changes")
    assert text.index("Watch points") < text.index("Version A: changes")


def test_valid_choice_requires_confirmation():
    result, _ = run(app(), ["A", "yes"])
    assert result == "A"


def test_unconfirmed_choice_loops_back():
    result, _ = run(app(), ["A", "no", "B", "y"])
    assert result == "B"


def test_skip_returns_none():
    assert run(app(), ["skip"])[0] is None


def test_invalid_input_is_re_asked():
    assert run(app(), ["Z", "", "C", "yes"])[0] == "C"


def test_empty_change_table_is_explicit():
    assert "no change" in format_changes_table([])


def test_version_without_change_table_cannot_be_offered():
    a = app()
    del a["versions"]["B"]["changes"]
    with pytest.raises(ReviewError):
        choose_version(a, ask=lambda _p: "A", say=lambda _m: None)


def test_missing_version_is_refused():
    a = app()
    del a["versions"]["C"]
    with pytest.raises(ReviewError):
        choose_version(a, ask=lambda _p: "A", say=lambda _m: None)


BLOCKED = {"A": {"verdict": "CORRECTIONS", "corrections": [
    {"severity": "blocking", "problem": "Claim not in master CV", "quote": "led 40 people"}]}}


def test_blocking_issue_is_displayed():
    _, text = run(app(critic=BLOCKED), ["skip"])
    assert "BLOCKING" in text and "led 40 people" in text


def test_blocked_version_needs_explicit_override():
    # without OVERRIDE the user goes back, then picks B
    result, _ = run(app(critic=BLOCKED), ["A", "nope", "B", "yes"])
    assert result == "B"


def test_override_allows_blocked_version():
    result, _ = run(app(critic=BLOCKED), ["A", "OVERRIDE", "yes"])
    assert result == "A"


def test_escalated_version_is_treated_as_blocked():
    crit = {"A": {"verdict": "ESCALATE", "corrections": [], "doubts_for_user": ["Is the 2021 date right?"]}}
    result, text = run(app(critic=crit), ["A", "no", "B", "yes"])
    assert result == "B" and "2021" in text


def test_table_cells_with_pipes_do_not_break_the_table():
    table = format_changes_table([{"location": "x", "before": "a|b", "after": "c", "type": "t"}])
    assert "a/b" in table
