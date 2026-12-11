"""
Backends for the pipeline: how the specialist phases are executed.

- FakeBackend: deterministic demo, no network, no API key. Clearly labelled
  DEMO. It exists so the app and its human decision points can be tried (and
  tested) without any cloud resource.
- ManagedBackend: runs each phase on the coordinator agent through the
  Managed Agents sessions API. NOT yet validated end to end against the live
  service: first real run needed, expect to adjust the result shapes.

Both return the same shapes, documented per method.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol

from tools.selection import MAX_SCORES

ROOT = Path(__file__).resolve().parents[1]


class BackendError(Exception):
    pass


class Backend(Protocol):
    name: str

    def evaluate(self, master_cv: str, criteria: dict, postings: list[dict]) -> list[dict]: ...
    def sort(self, scored: list[dict], n: int) -> dict: ...
    def investigate(self, postings: list[dict]) -> list[dict]: ...
    def write(self, master_cv: str, posting: dict, brief: dict, criteria: dict) -> dict: ...
    def critique(self, master_cv: str, posting: dict, application: dict) -> dict: ...


# --------------------------------------------------------------------- demo data

DEMO_CV = """[NAME]
Senior Data Scientist
[EMAIL] | [PHONE]

Skills: Python, SQL, scikit-learn, forecasting, A/B testing, dbt, Airflow

Experience
- Acme Analytics, Senior Data Scientist (2021-2025): built demand forecasting models that cut stock-outs by 18%.
- Acme Analytics, Data Scientist (2018-2021): ran A/B tests on pricing, adopted by 3 product teams.

Education
- MSc Applied Mathematics, 2018
"""

SAMPLE_RAW_CV = DEMO_CV.replace("[NAME]", "Jane Doe").replace(
    "[EMAIL] | [PHONE]", "jane.doe.demo@gmail.com | 06 00 00 00 00")

DEMO_POSTINGS = [
    {"id": "demo:1", "title": "Senior Data Scientist, Forecasting", "company": "Northwind Retail", "location": "Lyon",
     "url": "https://example.org/demo/1", "date_posted": "2026-12-08", "source": "demo", "salary": "60000-70000 EUR/year",
     "contract": "CDI", "description": "Build forecasting models in Python and SQL. A/B testing, dbt, Airflow. Senior level."},
    {"id": "demo:2", "title": "ML Engineer", "company": "Contoso Cloud", "location": "Paris",
     "url": "https://example.org/demo/2", "date_posted": "2026-12-05", "source": "demo", "salary": "",
     "contract": "CDI", "description": "Deploy models with Kubernetes and Spark on AWS. Python required. Senior."},
    {"id": "demo:3", "title": "Data Scientist, Pricing", "company": "Fabrikam", "location": "Lyon",
     "url": "https://example.org/demo/3", "date_posted": "2026-12-01", "source": "demo", "salary": "55000 EUR/year",
     "contract": "CDI", "description": "Pricing experiments, A/B testing, SQL, Python, scikit-learn. On-call duty required."},
    {"id": "demo:4", "title": "Junior Analyst", "company": "Globex", "location": "Nantes",
     "url": "https://example.org/demo/4", "date_posted": "2026-12-03", "source": "demo", "salary": "32000 EUR/year",
     "contract": "CDD", "description": "Reporting in Excel. No programming required."},
]

_TECH_WATCH = ("kubernetes", "spark", "aws")


def _words(text: str) -> set[str]:
    return {w.strip(".,;:()|-").lower() for w in text.split() if len(w) > 2}


class FakeBackend:
    name = "DEMO"

    def evaluate(self, master_cv, criteria, postings):
        cv_words = _words(master_cv)
        out = []
        for p in postings:
            desc = p["description"].lower()
            overlap = len(cv_words & _words(p["description"]))
            hits = [d for d in criteria.get("dealbreakers", []) if d and d.lower() in desc]
            out.append({
                "offer_id": p["id"],
                "scores": {
                    "skills": min(MAX_SCORES["skills"], overlap * 6),
                    "seniority": 18 if "senior" in desc else 6,
                    "location_contract": 13 if p["location"] in criteria.get("locations", []) else 7,
                    "sector_interest": 10,
                    "compensation": 8 if p.get("salary") else 5,
                },
                "justification": f"DEMO score from {overlap} shared keywords with the master CV.\n"
                                 f"Location: {p['location']}; contract: {p.get('contract') or 'unknown'}.",
                "dealbreakers_hit": [f"'{h}' appears in the posting" for h in hits],
                "unknowns": [] if p.get("salary") else ["salary"],
            })
        return out

    def sort(self, scored, n):
        ranked = sorted(scored, key=lambda x: x["total"], reverse=True)[:n]
        return {"selected": [{"id": s["offer_id"], "rank": i + 1, "note": "DEMO ranking by score"}
                             for i, s in enumerate(ranked)],
                "dropped": [], "borderline": [s["offer_id"] for s in ranked if s["total"] < 75]}

    def investigate(self, postings):
        line = {"text": "DEMO: not researched", "source": None, "date": None}
        return [{"offer_id": p["id"], "company": p["company"],
                 "brief": {k: dict(line) for k in ("activity", "size", "recent_news", "stack", "culture")},
                 "red_flags": []} for p in postings]

    def write(self, master_cv, posting, brief, criteria):
        lines = master_cv.splitlines()
        skills = next((l for l in lines if l.startswith("Skills:")), "")
        key_result = next((l for l in lines if l.startswith("- ") and any(c.isdigit() for c in l)), "")
        b = [l for l in lines if l != skills]
        b.insert(min(3, len(b)), skills)
        c = lines[:3] + ([f"Key result: {key_result[2:]}"] if key_result else []) + lines[3:]
        changes_b = [{"location": "Skills", "before": "after the header", "after": "first block", "type": "reordered"}]
        changes_c = [{"location": "Header", "before": "(no summary)",
                      "after": f"[[Key result: {key_result[2:]}]]", "type": "reordered"}] if key_result else []
        desc = posting["description"].lower()
        missing = [t for t in _TECH_WATCH if t in desc and t not in master_cv.lower()]
        return {
            "offer_id": posting["id"],
            "versions": {"A": {"cv": master_cv, "changes": []},
                         "B": {"cv": "\n".join(b), "changes": changes_b},
                         "C": {"cv": "\n".join(c), "changes": changes_c}},
            "cover_message": f"Hello, I am applying for the {posting['title']} role at {posting['company']}. "
                             "My forecasting and A/B testing work matches your needs. [NAME]",
            "questions_for_user": ["What are your salary expectations?", "What is your availability?"],
            "watch_points": [f"The posting mentions {t}, which is not in your master CV." for t in missing],
        }

    def critique(self, master_cv, posting, application):
        critic = {l: {"verdict": "OK", "corrections": [], "doubts_for_user": []} for l in "ABC"}
        if posting["id"] == "demo:1":
            critic["C"] = {"verdict": "CORRECTIONS", "doubts_for_user": [],
                           "corrections": [{"severity": "blocking", "check": 1, "quote": "Key result",
                                            "problem": "DEMO: simulated finding to show how the review gate blocks a version.",
                                            "suggested_fix": "n/a"}]}
        return {"application": application, "critic": critic}


# ------------------------------------------------------------------ live backend

class ManagedBackend:
    name = "LIVE"

    def __init__(self, language: str = "English") -> None:
        from anthropic import Anthropic

        coordinator = ROOT / ".coordinator_id"
        environment = ROOT / ".environment_id"
        if not coordinator.exists() or not environment.exists() or not os.environ.get("ANTHROPIC_API_KEY"):
            raise BackendError("Live mode needs ANTHROPIC_API_KEY, .coordinator_id and .environment_id.")
        self._client = Anthropic()
        self._session = self._client.beta.sessions.create(
            agent=coordinator.read_text().strip(), environment_id=environment.read_text().strip(),
            title="Job Search")
        self._language = language

    def _phase(self, phase: str, payload: dict) -> dict:
        header = f"Phase: {phase}\noutput_language: {self._language}\n"
        if phase == "evaluate":
            header += "The master CV was validated by the user.\n"
        text = header + json.dumps(payload, ensure_ascii=False)
        chunks: list[str] = []
        with self._client.beta.sessions.events.stream(self._session.id) as stream:
            self._client.beta.sessions.events.send(
                self._session.id, events=[{"type": "user.message", "content": [{"type": "text", "text": text}]}])
            for event in stream:
                if event.type == "agent.message":
                    chunks += [b.text for b in event.content if getattr(b, "type", None) == "text"]
                elif event.type == "session.status_idle":
                    break
        raw = "".join(chunks)
        start, end = raw.find("{"), raw.rfind("}")
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError:
            raise BackendError(f"Phase '{phase}': the coordinator did not return valid JSON.") from None
        if data.get("status") != "done":
            raise BackendError(f"Phase '{phase}' ended with status '{data.get('status')}': {data.get('to_decide')}")
        return data.get("results", {})

    def evaluate(self, master_cv, criteria, postings):
        return self._phase("evaluate", {"master_cv": master_cv, "criteria": criteria, "postings": postings})["scores"]

    def sort(self, scored, n):
        return self._phase("sort", {"scored": scored, "max_applications": n})

    def investigate(self, postings):
        return self._phase("investigate", {"postings": postings})["briefs"]

    def write(self, master_cv, posting, brief, criteria):
        return self._phase("write", {"master_cv": master_cv, "posting": posting, "brief": brief,
                                     "criteria": criteria})["application"]

    def critique(self, master_cv, posting, application):
        r = self._phase("critique", {"master_cv": master_cv, "posting": posting, "application": application})
        return {"application": r.get("application", application), "critic": r["critic"]}
