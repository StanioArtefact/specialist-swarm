from datetime import date

import httpx
import pytest

from tools.collectors.base import CollectorError, RateLimited, make_client
from tools.collectors.collect import collect_all
from tools.collectors.jobspy_module import MAX_QUERIES, RESULTS_PER_QUERY, collect_jobspy, parse_row
from tools.config import Criteria

TODAY = date(2026, 12, 11)


def criteria(**kw):
    base = dict(roles=["Data Scientist"], seniority="senior", locations=["Lyon"])
    return Criteria(**{**base, **kw})


def adzuna_result(i, created="2026-12-05T08:00:00Z", title="Data Scientist", company="Acme"):
    return {"id": str(i), "title": title, "description": "d", "created": created,
            "redirect_url": f"https://adzuna.fr/{i}", "company": {"display_name": company},
            "location": {"display_name": "Lyon"}}


def router(adzuna=None, ft_token=None, ft_search=None):
    def handler(request):
        host = request.url.host
        if "adzuna" in host:
            return adzuna(request) if adzuna else httpx.Response(200, json={"results": []})
        if "entreprise.francetravail" in host:
            return ft_token(request) if ft_token else httpx.Response(200, json={"access_token": "T"})
        if "geo.api" in host:
            return httpx.Response(200, json=[{"code": "69123"}])
        if "francetravail.io" in host:
            return ft_search(request) if ft_search else httpx.Response(200, json={"resultats": []})
        return httpx.Response(404)

    return make_client(transport=httpx.MockTransport(handler))


EXTRA = {"france_travail": dict(client_id="c", client_secret="s", sleep=lambda _s: None),
         "adzuna": dict(app_id="i", app_key="k", sleep=lambda _s: None)}


def test_merges_sources_dedupes_and_filters_by_age():
    adz = lambda r: httpx.Response(200, json={"results": [
        adzuna_result(1), adzuna_result(2, created="2026-09-01T00:00:00Z", title="Old role"), adzuna_result(3)]})
    ft = lambda r: httpx.Response(200, json={"resultats": [
        {"id": "9", "intitule": "Data Scientist", "entreprise": {"nom": "Acme"},
         "lieuTravail": {"libelle": "Lyon"}, "dateCreation": "2026-12-06T00:00:00Z"}]})
    result = collect_all(criteria(), client=router(adzuna=adz, ft_search=ft), today=TODAY, extra_kwargs=EXTRA)
    assert result.sources == {"france_travail": "ok", "adzuna": "ok"}
    assert [p.id for p in result.postings] == ["france_travail:9"]  # same company/title/location collapsed
    reasons = {d["reason"] for d in result.dropped}
    assert "duplicate" in reasons and "older than 30 days" in reasons


def test_one_source_failing_does_not_stop_the_others():
    adz = lambda r: httpx.Response(200, json={"results": [adzuna_result(1)]})
    result = collect_all(criteria(), client=router(adzuna=adz, ft_token=lambda r: httpx.Response(500)),
                         today=TODAY, extra_kwargs=EXTRA)
    assert result.sources["france_travail"].startswith("error:")
    assert result.sources["adzuna"] == "ok" and len(result.postings) == 1


def test_rate_limited_source_is_reported_and_others_continue():
    adz = lambda r: httpx.Response(429)
    result = collect_all(criteria(), client=router(adzuna=adz), today=TODAY, extra_kwargs=EXTRA)
    assert result.sources["adzuna"] == "rate_limited" and result.sources["france_travail"] == "ok"


def test_missing_credentials_are_reported_as_skipped(monkeypatch):
    for v in ("FRANCE_TRAVAIL_CLIENT_ID", "FRANCE_TRAVAIL_CLIENT_SECRET", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        monkeypatch.delenv(v, raising=False)
    result = collect_all(criteria(), client=router(), today=TODAY)
    assert all(s.startswith("skipped") for s in result.sources.values())
    assert result.postings == []


def test_rss_and_career_sources_are_optional():
    result = collect_all(criteria(), client=router(), today=TODAY, extra_kwargs=EXTRA)
    assert set(result.sources) == {"france_travail", "adzuna"}


def test_jobspy_is_not_run_unless_enabled():
    result = collect_all(criteria(), client=router(), today=TODAY, extra_kwargs=EXTRA)
    assert "jobspy" not in result.sources


def test_jobspy_runs_when_enabled_with_injected_scraper():
    rows = [{"title": "DS", "company": "Beta", "location": "Lyon", "job_url": "https://l/1", "site": "linkedin"}]
    extra = {**EXTRA, "jobspy": dict(scraper=lambda **kw: rows, sleep=lambda _s: None)}
    result = collect_all(criteria(jobspy_enabled=True), client=router(), today=TODAY, extra_kwargs=extra)
    assert result.sources["jobspy"] == "ok" and result.postings[0].source == "jobspy:linkedin"


def test_to_dict_is_json_ready():
    import json

    result = collect_all(criteria(), client=router(adzuna=lambda r: httpx.Response(200, json={"results": [adzuna_result(1)]})),
                         today=TODAY, extra_kwargs=EXTRA)
    assert json.loads(json.dumps(result.to_dict()))["postings"][0]["date_posted"] == "2026-12-05"


# ----------------------------------------------------------------- JobSpy

def test_jobspy_refuses_when_disabled():
    called = []
    with pytest.raises(CollectorError):
        collect_jobspy(criteria(), scraper=lambda **kw: called.append(1) or [])
    assert called == []


def test_jobspy_low_volume_and_pauses():
    calls, pauses = [], []
    c = criteria(jobspy_enabled=True, roles=["a", "b"], locations=["Paris", "Lyon", "Nice"])
    collect_jobspy(c, scraper=lambda **kw: calls.append(kw) or [], sleep=pauses.append)
    assert len(calls) == MAX_QUERIES and len(pauses) == MAX_QUERIES - 1
    assert all(k["results_wanted"] == RESULTS_PER_QUERY for k in calls)


def test_jobspy_stops_at_first_error():
    calls = []

    def scraper(**kw):
        calls.append(kw)
        raise RuntimeError("boom")

    with pytest.raises(CollectorError):
        collect_jobspy(criteria(jobspy_enabled=True, roles=["a", "b", "c"]), scraper=scraper, sleep=lambda _s: None)
    assert len(calls) == 1


def test_jobspy_429_raises_rate_limited():
    def scraper(**kw):
        raise RuntimeError("HTTP 429 Too Many Requests")

    with pytest.raises(RateLimited):
        collect_jobspy(criteria(jobspy_enabled=True), scraper=scraper)


def test_jobspy_has_no_credential_parameters():
    import inspect

    params = inspect.signature(collect_jobspy).parameters
    assert not any(w in n for n in params for w in ("user", "pass", "cred", "token", "key"))


def test_parse_row_handles_nan_and_missing():
    nan = float("nan")
    p = parse_row({"title": "DS", "company": nan, "location": None, "job_url": "https://x/1",
                   "min_amount": nan, "max_amount": nan, "site": "indeed"})
    assert p.company == "" and p.location == "" and p.salary == "" and p.source == "jobspy:indeed"
