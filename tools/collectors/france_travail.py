"""
France Travail collector ("Offres d'emploi v2").

VERIFICATION STATUS. The official docs were not reachable when this was written.
Taken from secondary sources: token URL, form fields, search path, `range`
pagination (max 150 per page), the `resultats` key, and 10 calls/s. Offer
field names come from recollection of the API and are read defensively with
`.get()`. Confirm against the live API with real credentials before relying
on: contract codes, status codes (200/206/204 are all handled), the
`commune` code for cities with arrondissements (Paris, Lyon, Marseille), and
the scope string.

To avoid depending on unverified parameters we send only: motsCles, commune,
typeContrat (only when exactly one of CDI/CDD is wanted) and range. The age
filter is applied client-side by the caller.

Credentials: FRANCE_TRAVAIL_CLIENT_ID / FRANCE_TRAVAIL_CLIENT_SECRET (never logged).
"""

from __future__ import annotations

import os
import time

import httpx

from tools.collectors.base import (
    CollectorError,
    Posting,
    Sleeper,
    clean_text,
    make_client,
    parse_date,
    safe_request,
)
from tools.config import Criteria

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=/partenaire"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
GEO_URL = "https://geo.api.gouv.fr/communes"
SCOPE = "api_offresdemploiv2 o2dsoffre"
PAGE_SIZE = 150
PAUSE_SECONDS = 0.2  # well under the 10 calls/s reported limit
TOKEN_MARGIN_SECONDS = 60


class TokenProvider:
    """Fetches and caches an OAuth2 client-credentials token."""

    def __init__(self, client: httpx.Client, client_id: str, client_secret: str, clock=time.monotonic) -> None:
        self._client, self._id, self._secret, self._clock = client, client_id, client_secret, clock
        self._token: str | None = None
        self._expires_at = 0.0

    def get(self) -> str:
        if self._token and self._clock() < self._expires_at:
            return self._token
        response = safe_request(
            self._client, "POST", TOKEN_URL,
            data={"grant_type": "client_credentials", "client_id": self._id,
                  "client_secret": self._secret, "scope": SCOPE},
        )
        try:
            payload = response.json()
            self._token = payload["access_token"]
            lifetime = float(payload.get("expires_in", 1500))
        except (ValueError, KeyError, TypeError):
            raise CollectorError("France Travail token response was invalid.") from None
        self._expires_at = self._clock() + max(lifetime - TOKEN_MARGIN_SECONDS, 0)
        return self._token


def resolve_commune(client: httpx.Client, name: str) -> str | None:
    """City name -> INSEE code via the public geo API. Only the city name is sent."""
    response = safe_request(client, "GET", GEO_URL,
                            params={"nom": name, "fields": "nom,code", "boost": "population", "limit": 1})
    try:
        data = response.json()
    except ValueError:
        return None
    return data[0].get("code") if data else None


def parse_offer(offer: dict) -> Posting:
    place = offer.get("lieuTravail") or {}
    company = offer.get("entreprise") or {}
    origin = offer.get("origineOffre") or {}
    salary = offer.get("salaire") or {}
    return Posting(
        id=f"france_travail:{offer.get('id', '')}",
        title=clean_text(offer.get("intitule", ""), 300),
        company=clean_text(company.get("nom", ""), 200),
        location=clean_text(place.get("libelle", ""), 200),
        url=origin.get("urlOrigine", ""),
        date_posted=parse_date(offer.get("dateCreation")),
        description=clean_text(offer.get("description", "")),
        source="france_travail",
        salary=clean_text(salary.get("libelle", ""), 200),
        contract=clean_text(offer.get("typeContrat", ""), 50),
    )


def collect_france_travail(
    criteria: Criteria,
    *,
    client: httpx.Client | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    pages: int = 1,
    sleep: Sleeper = time.sleep,
) -> list[Posting]:
    client_id = client_id or os.environ.get("FRANCE_TRAVAIL_CLIENT_ID")
    client_secret = client_secret or os.environ.get("FRANCE_TRAVAIL_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CollectorError("France Travail credentials missing (FRANCE_TRAVAIL_CLIENT_ID / _SECRET).")

    client = client or make_client()
    tokens = TokenProvider(client, client_id, client_secret)

    wanted = [c for c in criteria.contract_types if c in {"CDI", "CDD"}]
    contract = wanted[0] if len(criteria.contract_types) == 1 and wanted else None

    communes: list[str | None] = []
    for place in criteria.locations:
        code = resolve_commune(client, place)
        if code:
            communes.append(code)
    if not communes:
        communes = [None]  # no usable location: search nationwide

    postings: list[Posting] = []
    first = True
    for role in criteria.roles:
        for commune in communes:
            for page in range(pages):
                if not first:
                    sleep(PAUSE_SECONDS)
                first = False
                params: dict = {"motsCles": role, "range": f"{page * PAGE_SIZE}-{(page + 1) * PAGE_SIZE - 1}"}
                if commune:
                    params["commune"] = commune
                if contract:
                    params["typeContrat"] = contract
                response = safe_request(
                    client, "GET", SEARCH_URL, ok=(200, 204, 206), params=params,
                    headers={"Authorization": f"Bearer {tokens.get()}"},
                )
                if response.status_code == 204 or not response.content:
                    break
                try:
                    offers = response.json().get("resultats", [])
                except ValueError:
                    raise CollectorError("France Travail returned invalid JSON.") from None
                postings.extend(parse_offer(o) for o in offers)
                if response.status_code != 206 and len(offers) < PAGE_SIZE:
                    break
    return postings
