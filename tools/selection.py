"""
Deterministic selection logic (no LLM): score totals, hard filters, top N.

The Evaluator gives sub-scores; the arithmetic and the elimination rules live
here so they are exact and cannot be talked around.
"""

from __future__ import annotations

from tools.config import Criteria

MAX_SCORES = {"skills": 40, "seniority": 20, "location_contract": 15, "sector_interest": 15, "compensation": 10}


def total_score(scores: dict) -> int:
    """Sum the five sub-scores. Raises ValueError on missing or out-of-range values."""
    total = 0
    for name, maximum in MAX_SCORES.items():
        value = scores.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
            raise ValueError(f"Invalid score for '{name}' (expected an integer 0-{maximum}).")
        total += value
    return total


def apply_hard_filters(scored: list[dict], postings_by_id: dict[str, dict], criteria: Criteria):
    """Return (passed, eliminated). Every elimination carries a one-line reason."""
    excluded = [e.lower() for e in criteria.excluded_employers]
    passed, eliminated = [], []
    for item in scored:
        offer_id = item.get("offer_id", "?")
        try:
            total = total_score(item.get("scores") or {})
        except ValueError as exc:
            eliminated.append({"id": offer_id, "reason": f"invalid scores: {exc}"})
            continue
        company = (postings_by_id.get(offer_id, {}).get("company") or "").lower()
        if any(e and e in company for e in excluded):
            eliminated.append({"id": offer_id, "reason": "excluded employer"})
        elif item.get("dealbreakers_hit"):
            eliminated.append({"id": offer_id, "reason": "dealbreaker: " + "; ".join(item["dealbreakers_hit"])})
        elif total < criteria.min_score:
            eliminated.append({"id": offer_id, "reason": f"score {total} below threshold {criteria.min_score}"})
        else:
            passed.append({**item, "total": total})
    return passed, eliminated


def top_n(passed: list[dict], n: int) -> tuple[list[dict], list[dict]]:
    ranked = sorted(passed, key=lambda x: x["total"], reverse=True)
    return ranked[:n], [{"id": x["offer_id"], "reason": f"outside top {n}"} for x in ranked[n:]]
