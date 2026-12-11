from datetime import date

import httpx
import pytest

from tools.collectors.adzuna import PAGE_SIZE, collect_adzuna, parse_result
from tools.collectors.base import CollectorError, RateLimited, make_client
from tools.config import Criteria

RESULT = {
    "id": "123", "title": "Data <b>Scientist</b>", "description": "Snippet &amp; more...",
    "created": "2026-12-05T08:00:00Z", "redirect_url": "https://adzuna.fr/land/123",
    "salary_min": 55000, "salary_max": 65000, "salary_is_predicted": "0",
    "location": {"display_name": "Paris, Ile-de-France", "area": ["France", "Paris"]},
    "company": {"display_name": "Acme"},
}


def criteria(**kw):
    base = dict(roles=["Data Scientist"], seniority="senior", locations=["Paris"])
    return Criteria(**{**base, **kw})


def client_with(handler, calls=None):
    def wrapped(request):
        if calls is not None:
            calls.append(request)
        return handler(request)

    return make_client(transport=httpx.MockTransport(wrapped))


def ok(results):
    return lambda r: httpx.Response(200, json={"results": results})


# ------------------------------------------------------------------ parsing

def test_parse_result():
    p = parse_result(RESULT)
    assert p.id == "adzuna:123" and p.title == "Data Scientist" and p.company == "Acme"
    assert p.location == "Paris, Ile-de-France" and p.date_posted == date(2026, 12, 5)
    assert p.description == "Snippet & more..." and p.salary == "55000-65000 EUR/year"
    assert p.source == "adzuna" and p.url == "https://adzuna.fr/land/123"


def test_parse_result_marks_predicted_salary():
    assert "estimated" in parse_result({**RESULT, "salary_is_predicted": "1"}).salary


def test_parse_result_handles_missing_optional_fields():
    p = parse_result({"id": "9", "title": "X"})
    assert p.company == "" and p.location == "" and p.salary == "" and p.date_posted is None


# --------------------------------------------------------------- collection

def test_collect_sends_expected_params():
    calls = []
    collect_adzuna(criteria(min_salary_eur=50000), client=client_with(ok([RESULT]), calls),
                   app_id="id", app_key="key", sleep=lambda _s: None)
    req = calls[0]
    assert req.url.path == "/v1/api/jobs/fr/search/1"
    q = dict(req.url.params)
    assert q["what"] == "Data Scientist" and q["where"] == "Paris" and q["salary_min"] == "50000"
    assert q["permanent"] == "1" and q["content-type"] == "application/json"
    assert q["max_days_old"] == "30" and q["results_per_page"] == str(PAGE_SIZE)


def test_non_cdi_does_not_force_permanent():
    calls = []
    collect_adzuna(criteria(contract_types=["CDI", "CDD"]), client=client_with(ok([]), calls),
                   app_id="i", app_key="k", sleep=lambda _s: None)
    assert "permanent" not in dict(calls[0].url.params)


def test_one_request_per_role_and_place_with_pauses():
    calls, pauses = [], []
    c = criteria(roles=["Data Scientist", "ML Engineer"], locations=["Paris", "Lyon"])
    collect_adzuna(c, client=client_with(ok([]), calls), app_id="i", app_key="k", sleep=pauses.append)
    assert len(calls) == 4 and len(pauses) == 3


def test_pagination_stops_on_short_page():
    calls = []
    full = [{**RESULT, "id": str(i)} for i in range(PAGE_SIZE)]
    pages = iter([full, [RESULT]])
    collect_adzuna(criteria(), client=client_with(lambda r: httpx.Response(200, json={"results": next(pages)}), calls),
                   app_id="i", app_key="k", pages=5, sleep=lambda _s: None)
    assert len(calls) == 2


def test_no_location_omits_where():
    calls = []
    collect_adzuna(criteria(locations=[]), client=client_with(ok([]), calls),
                   app_id="i", app_key="k", sleep=lambda _s: None)
    assert "where" not in dict(calls[0].url.params)


# -------------------------------------------------------------------- errors

def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    with pytest.raises(CollectorError):
        collect_adzuna(criteria(), client=client_with(ok([])))


def test_credentials_from_environment(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "envid")
    monkeypatch.setenv("ADZUNA_APP_KEY", "envkey")
    calls = []
    collect_adzuna(criteria(), client=client_with(ok([]), calls), sleep=lambda _s: None)
    assert dict(calls[0].url.params)["app_id"] == "envid"


def test_429_raises_rate_limited_and_stops():
    calls = []
    with pytest.raises(RateLimited):
        collect_adzuna(criteria(roles=["a", "b", "c"]), client=client_with(lambda r: httpx.Response(429), calls),
                       app_id="i", app_key="k", sleep=lambda _s: None)
    assert len(calls) == 1


def test_error_message_does_not_leak_key():
    with pytest.raises(CollectorError) as exc:
        collect_adzuna(criteria(), client=client_with(lambda r: httpx.Response(401)),
                       app_id="myid", app_key="SECRETKEY", sleep=lambda _s: None)
    assert "SECRETKEY" not in str(exc.value) and "myid" not in str(exc.value)


def test_invalid_json_is_reported():
    with pytest.raises(CollectorError):
        collect_adzuna(criteria(), client=client_with(lambda r: httpx.Response(200, text="not json")),
                       app_id="i", app_key="k", sleep=lambda _s: None)
