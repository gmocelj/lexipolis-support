#!/usr/bin/env python3
"""PreToolUse hook (Edit|Write|MultiEdit): ask before the agent edits a file
that decides what the sensors check (lint configs, analyzer severities,
thresholds, baselines, the harness itself).

The list comes from "protected" in .harness/sensors.json. "guard_mode" decides:
"ask" (default) — the human sees the reason and decides; "deny" — for unattended
agents, the agent is refused with a reason it can act on; "off". Unprotected
files pass through untouched.

Set HARNESS_DISABLE=1 to switch every harness hook off for a session.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import sensors  # noqa: E402


def main() -> int:
    if os.environ.get("HARNESS_DISABLE") == "1":
        return 0
    try:
        data = json.load(sys.stdin)
        cfg = sensors.load_config()
    except (ValueError, sensors.ConfigError):
        return 0
    path = (data.get("tool_input") or {}).get("file_path")
    if not path:
        return 0
    full = Path(path)
    if not full.is_absolute():
        full = Path(data.get("cwd") or os.getcwd()) / full
    rel = os.path.relpath(str(full.resolve()), str(sensors.ROOT))
    if rel.startswith(".."):
        return 0
    globs = list(cfg.get("protected", [])) + [".harness/sensors.json", ".harness/baseline.json"]
    if not sensors.matches(rel, globs):
        return 0
    mode = cfg.get("guard_mode", "ask")
    if mode == "off":
        return 0
    if mode == "deny":
        # Unattended agents: nobody would answer a prompt, so tell the agent directly.
        decision, reason = "deny", (
            f"Harness: {rel} controls what the quality sensors check, so agents may not edit it. "
            "Fix the code instead. If the configuration really needs to change, stop and explain "
            "the proposed change and why in your answer; a human will apply it.")
    else:
        decision, reason = "ask", (
            f"Harness: {rel} controls what the quality sensors check. Approve only if you "
            "asked for this change (weakening a rule or threshold hides problems).")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
