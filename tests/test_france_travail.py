from datetime import date

import httpx
import pytest

from tools.collectors.base import CollectorError, RateLimited, make_client
from tools.collectors.france_travail import (
    PAGE_SIZE,
    SCOPE,
    TokenProvider,
    collect_france_travail,
    parse_offer,
    resolve_commune,
)
from tools.config import Criteria

OFFER = {
    "id": "123ABCD", "intitule": "Data Scientist", "description": "<p>Build models</p>",
    "dateCreation": "2026-12-02T08:11:00.000Z",
    "lieuTravail": {"libelle": "69 - LYON 03"}, "entreprise": {"nom": "ACME"},
    "typeContrat": "CDI", "salaire": {"libelle": "Annuel de 40000 Euros a 50000 Euros"},
    "origineOffre": {"urlOrigine": "https://example.org/offre/123ABCD"},
}


def criteria(**kw):
    base = dict(roles=["Data Scientist"], seniority="senior", locations=["Lyon"])
    return Criteria(**{**base, **kw})


class Fake:
    """Routes token / geo / search requests and records them."""

    def __init__(self, search=None, token=None, geo=None):
        self.calls = []
        self.search = search or (lambda r: httpx.Response(200, json={"resultats": [OFFER]}))
        self.token = token or (lambda r: httpx.Response(200, json={"access_token": "TOK", "expires_in": 1500}))
        self.geo = geo or (lambda r: httpx.Response(200, json=[{"nom": "Lyon", "code": "69123"}]))

    def __call__(self, request):
        self.calls.append(request)
        host = request.url.host
        if "entreprise.francetravail.fr" in host:
            return self.token(request)
        if "geo.api.gouv.fr" in host:
            return self.geo(request)
        return self.search(request)

    def client(self):
        return make_client(transport=httpx.MockTransport(self))

    def of(self, host_part):
        return [c for c in self.calls if host_part in c.url.host]


def run(fake, crit=None, **kw):
    return collect_france_travail(crit or criteria(), client=fake.client(), client_id="cid",
                                  client_secret="SECRET", sleep=lambda _s: None, **kw)


# ------------------------------------------------------------------ parsing

def test_parse_offer():
    p = parse_offer(OFFER)
    assert p.id == "france_travail:123ABCD" and p.title == "Data Scientist" and p.company == "ACME"
    assert p.location == "69 - LYON 03" and p.date_posted == date(2026, 12, 2)
    assert p.description == "Build models" and p.contract == "CDI" and p.url.endswith("123ABCD")
    assert "40000" in p.salary and p.source == "france_travail"


def test_parse_offer_with_missing_fields_invents_nothing():
    p = parse_offer({"id": "1", "intitule": "X"})
    assert (p.company, p.location, p.url, p.salary, p.contract) == ("", "", "", "", "")


# -------------------------------------------------------------------- token

def test_token_request_shape():
    f = Fake()
    run(f)
    req = f.of("entreprise.francetravail.fr")[0]
    assert req.method == "POST" and req.url.params["realm"] == "/partenaire"
    body = req.content.decode()
    assert "grant_type=client_credentials" in body and "client_id=cid" in body
    assert SCOPE.replace(" ", "+") in body


def test_token_is_cached_across_requests():
    f = Fake()
    run(f, criteria(roles=["a", "b", "c"]))
    assert len(f.of("entreprise.francetravail.fr")) == 1
    assert all(c.headers["authorization"] == "Bearer TOK" for c in f.of("api.francetravail.io"))


def test_token_refreshes_after_expiry():
    now = [0.0]
    f = Fake()
    provider = TokenProvider(f.client(), "cid", "SECRET", clock=lambda: now[0])
    provider.get()
    now[0] = 10_000
    provider.get()
    assert len(f.of("entreprise.francetravail.fr")) == 2


def test_token_failure_does_not_leak_secret():
    f = Fake(token=lambda r: httpx.Response(401))
    with pytest.raises(CollectorError) as exc:
        run(f)
    assert "SECRET" not in str(exc.value)


def test_invalid_token_payload():
    f = Fake(token=lambda r: httpx.Response(200, json={"nope": 1}))
    with pytest.raises(CollectorError):
        run(f)


# ------------------------------------------------------------------- search

def test_search_params_and_geo_resolution():
    f = Fake()
    [p] = run(f)
    q = dict(f.of("api.francetravail.io")[0].url.params)
    assert q == {"motsCles": "Data Scientist", "range": "0-149", "commune": "69123", "typeContrat": "CDI"}
    assert dict(f.of("geo.api.gouv.fr")[0].url.params)["nom"] == "Lyon"
    assert p.id == "france_travail:123ABCD"


def test_single_contract_type_is_sent():
    f = Fake()
    run(f, criteria(contract_types=["CDD"]))
    assert dict(f.of("api.francetravail.io")[0].url.params)["typeContrat"] == "CDD"


def test_several_contract_types_are_not_sent():
    f = Fake()
    run(f, criteria(contract_types=["CDI", "CDD"]))
    assert "typeContrat" not in dict(f.of("api.francetravail.io")[0].url.params)


def test_unknown_city_falls_back_to_nationwide():
    f = Fake(geo=lambda r: httpx.Response(200, json=[]))
    run(f)
    assert "commune" not in dict(f.of("api.francetravail.io")[0].url.params)


def test_204_means_no_results():
    f = Fake(search=lambda r: httpx.Response(204))
    assert run(f) == []


def test_206_partial_content_continues_to_next_page():
    pages = iter([httpx.Response(206, json={"resultats": [OFFER] * 3}),
                  httpx.Response(200, json={"resultats": [OFFER]})])
    f = Fake(search=lambda r: next(pages))
    assert len(run(f, pages=3)) == 4
    assert [dict(c.url.params)["range"] for c in f.of("api.francetravail.io")] == ["0-149", "150-299"]


def test_short_200_page_stops_pagination():
    f = Fake()
    run(f, pages=5)
    assert len(f.of("api.francetravail.io")) == 1


def test_one_request_per_role_with_pauses():
    pauses = []
    f = Fake()
    collect_france_travail(criteria(roles=["a", "b", "c"]), client=f.client(), client_id="c",
                           client_secret="s", sleep=pauses.append)
    assert len(f.of("api.francetravail.io")) == 3 and len(pauses) == 2


def test_429_stops_immediately():
    f = Fake(search=lambda r: httpx.Response(429))
    with pytest.raises(RateLimited):
        run(f, criteria(roles=["a", "b", "c"]))
    assert len(f.of("api.francetravail.io")) == 1


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_ID", raising=False)
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_SECRET", raising=False)
    with pytest.raises(CollectorError):
        collect_france_travail(criteria(), client=Fake().client())


def test_resolve_commune_handles_bad_json():
    c = make_client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="x")))
    assert resolve_commune(c, "Lyon") is None


def test_page_size_matches_documented_maximum():
    assert PAGE_SIZE == 150
