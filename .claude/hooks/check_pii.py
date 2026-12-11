#!/usr/bin/env python3
"""
Claude Code PreToolUse hook: block writing CV-like content that contains
personal identifiers.

Reads the hook payload (JSON) on stdin. For Write/Edit calls whose target path
looks like CV or output content, it scans the new content with
tools/pii_check.py. If identifiers are found, it exits with code 2 and prints
the KIND and LINE of each finding on stderr (never the matched text), which
blocks the tool call and tells Claude why.

Scope: paths under outputs/, or file names containing "cv", "resume" or
"master". Tests, skills, docs and the hook itself are out of scope.

Optional: set JOB_SWARM_KNOWN_IDENTITY="First Last;other string" to also
block the user's own name.
"""

import json
import os
import re
import sys
from pathlib import Path

PROJECT_DIR = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(PROJECT_DIR))

from tools.pii_check import find_pii  # noqa: E402

EXCLUDED_TOP_DIRS = {"tests", "skills", ".claude", ".venv", "tools"}
IN_SCOPE_NAME = re.compile(r"(?:^|[^a-z])(cv|resume|master)(?:[^a-z]|$)", re.IGNORECASE)


def in_scope(file_path: str) -> bool:
    p = Path(file_path)
    try:
        rel = p.resolve().relative_to(PROJECT_DIR.resolve())
    except ValueError:
        return False
    parts = rel.parts
    if not parts or parts[0] in EXCLUDED_TOP_DIRS:
        return False
    return parts[0] == "outputs" or bool(IN_SCOPE_NAME.search(rel.name))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0  # unreadable payload: do not block

    tool_input = payload.get("tool_input") or {}
    file_path = tool_input.get("file_path")
    if not file_path or not in_scope(file_path):
        return 0

    content = tool_input.get("content") or tool_input.get("new_string") or ""
    identity = [s for s in os.environ.get("JOB_SWARM_KNOWN_IDENTITY", "").split(";") if s.strip()]
    findings = find_pii(content, identity)
    if not findings:
        return 0

    details = ", ".join(f"{f.kind} (line {f.line})" for f in findings)
    print(
        f"Blocked: personal identifiers detected in content for {Path(file_path).name}: {details}. "
        "CV content must be anonymized and use placeholders such as [NAME], [EMAIL], [PHONE].",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
