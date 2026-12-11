"""
Follow-up tracker backed by `suivi.csv` (git-ignored). Plain code, no LLM.

Columns hold only offer metadata and the user's own status: no CV content.
The follow-up date is the application date + 7 days.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

COLUMNS = ["offer_id", "title", "company", "url", "score", "status", "cv_version", "applied_on", "follow_up_on"]
STATUSES = ("prepared", "chosen", "applied", "followed_up", "interview", "rejected", "withdrawn")
FOLLOW_UP_DAYS = 7


class Tracker:
    def __init__(self, path: Path | str = "suivi.csv") -> None:
        self.path = Path(path)

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        with open(self.path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _write(self, rows: list[dict]) -> None:
        with open(self.path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def upsert(self, offer_id: str, **fields) -> dict:
        """Create or update the row of an offer. Unknown columns are rejected."""
        bad = set(fields) - (set(COLUMNS) - {"offer_id"})
        if bad:
            raise ValueError(f"Unknown columns: {sorted(bad)}")
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(f"Invalid status. Valid: {STATUSES}")
        rows = self.rows()
        row = next((r for r in rows if r["offer_id"] == offer_id), None)
        if row is None:
            row = {c: "" for c in COLUMNS} | {"offer_id": offer_id}
            rows.append(row)
        row.update({k: "" if v is None else str(v) for k, v in fields.items()})
        self._write(rows)
        return row

    def mark_applied(self, offer_id: str, on: date | None = None) -> dict:
        """Record the application date and schedule the follow-up at D+7."""
        on = on or date.today()
        return self.upsert(offer_id, status="applied", applied_on=on.isoformat(),
                           follow_up_on=(on + timedelta(days=FOLLOW_UP_DAYS)).isoformat())

    def due_follow_ups(self, today: date | None = None) -> list[dict]:
        today = today or date.today()
        return [r for r in self.rows()
                if r["status"] == "applied" and r["follow_up_on"] and date.fromisoformat(r["follow_up_on"]) <= today]
