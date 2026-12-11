"""
Review gate: the user cannot pick a CV version without first seeing what changed.

`choose_version` is the only way the runner gets a chosen version. It:
1. shows, in this order, the questions for the user, the writer's watch points,
   the critic's doubts and open blocking issues (the risks first);
2. shows the before/after table of EVERY version;
3. only then asks for the choice, and refuses a version that has no change
   table or that still has blocking issues, unless the user explicitly types
   OVERRIDE;
4. asks for a final explicit confirmation of the chosen version.

This is code, not a prompt: a model cannot skip it. It does not replace the
user's own reading; it makes sure there is something to read.
"""

from __future__ import annotations

from typing import Callable

LABELS = ("A", "B", "C")
OVERRIDE = "OVERRIDE"


class ReviewError(Exception):
    pass


def format_changes_table(changes: list[dict]) -> str:
    if not changes:
        return "  (no change from the master CV)"
    rows = ["  | Location | Before | After | Type |", "  |---|---|---|---|"]
    for c in changes:
        cells = [str(c.get(k, "")).replace("|", "/").replace("\n", " ") for k in ("location", "before", "after", "type")]
        rows.append("  | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def open_blocking(critic_result: dict | None) -> list[dict]:
    """Blocking corrections still open in the last critic verdict of a version."""
    if not critic_result:
        return []
    return [c for c in critic_result.get("corrections", []) if c.get("severity") == "blocking"]


def _check_structure(application: dict) -> dict:
    versions = application.get("versions") or {}
    missing = [lbl for lbl in LABELS if lbl not in versions]
    if missing:
        raise ReviewError(f"Missing versions: {missing}.")
    for lbl in LABELS:
        if "changes" not in versions[lbl]:
            raise ReviewError(f"Version {lbl} has no change table: it cannot be offered for choice.")
    return versions


def validate_choice(application: dict, label: str, *, confirmed: bool, override: bool = False) -> None:
    """Non-interactive form of the same rules, for UIs. Raises ReviewError if the choice is not allowed."""
    versions = _check_structure(application)
    if label not in versions:
        raise ReviewError(f"Unknown version '{label}'.")
    if not confirmed:
        raise ReviewError("Confirm that you have read the change table of this version.")
    result = (application.get("critic") or {}).get(label) or {}
    if (open_blocking(result) or result.get("verdict") == "ESCALATE") and not override:
        raise ReviewError(f"Version {label} still has open blocking issues from the Critic.")


def choose_version(
    application: dict,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
) -> str | None:
    """Display the risks and change tables, then return 'A', 'B' or 'C' (None = skip)."""
    versions = _check_structure(application)
    critic = application.get("critic") or {}

    say(f"=== Offer {application.get('offer_id', '?')} : review before choosing ===")

    questions = application.get("questions_for_user") or []
    if questions:
        say("\nQuestions for you (not guessed):")
        for q in questions:
            say(f"  - {q}")

    watch = application.get("watch_points") or []
    if watch:
        say("\nWatch points:")
        for w in watch:
            say(f"  - {w}")

    for lbl in LABELS:
        result = critic.get(lbl) or {}
        doubts = result.get("doubts_for_user") or []
        blocking = open_blocking(result)
        if doubts or blocking or result.get("verdict") == "ESCALATE":
            say(f"\nCritic, version {lbl} (verdict: {result.get('verdict', 'none')}):")
            for d in doubts:
                say(f"  doubt: {d}")
            for b in blocking:
                say(f"  BLOCKING: {b.get('problem', '')} [{b.get('quote', '')}]")

    for lbl in LABELS:
        say(f"\n--- Version {lbl}: changes against the master CV ---")
        say(format_changes_table(versions[lbl]["changes"]))

    while True:
        choice = ask("\nChoose a version (A/B/C) or 'skip': ").strip().upper()
        if choice == "SKIP":
            return None
        if choice not in LABELS:
            say("Please answer A, B, C or skip.")
            continue

        blocking = open_blocking(critic.get(choice))
        if blocking or (critic.get(choice) or {}).get("verdict") == "ESCALATE":
            say(f"Version {choice} still has open blocking issues from the Critic.")
            if ask(f"Type {OVERRIDE} to choose it anyway, anything else to go back: ").strip() != OVERRIDE:
                continue

        if ask(f"Confirm version {choice}: you have read its change table (yes/no): ").strip().lower() in {"y", "yes"}:
            return choice
        say("Not confirmed.")
