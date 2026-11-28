#!/usr/bin/env python3
"""PostToolUse hook (Edit|Write|MultiEdit): fast per-file sensors.

Runs the `on_edit` sensors from .harness/sensors.json whose `paths` match the
edited file. Findings go to stderr with exit code 2, which Claude Code shows to
the agent next to the tool result. Silent (exit 0) when the file is clean, not
covered by any sensor, or outside the project.

Set HARNESS_DISABLE=1 to switch every harness hook off for a session.
"""

from __future__ import annotations

import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import sensors  # noqa: E402  (sibling module in .harness/)


def main() -> int:
    if os.environ.get("HARNESS_DISABLE") == "1":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    tool_input = data.get("tool_input") or {}
    tool_response = data.get("tool_response") or {}
    path = tool_input.get("file_path") or tool_input.get("path") or tool_response.get("filePath")
    if not path:
        return 0
    full = Path(path)
    if not full.is_absolute():
        full = Path(data.get("cwd") or os.getcwd()) / full
    try:
        rel = os.path.relpath(str(full.resolve()), str(sensors.ROOT))
    except ValueError:
        return 0
    if rel.startswith(".."):
        return 0
    try:
        cfg = sensors.load_config()
    except sensors.ConfigError as exc:
        print(f"harness: {exc}", file=sys.stderr)
        return 0  # a broken config must not block editing; Stop hook reports it
    results = sensors.run_edit(cfg, rel)
    bad = [r for r in results if r["status"] in ("fail", "error", "warn")]
    if not bad:
        return 0
    report = sensors.format_agent(bad, f"after edit of {rel}", cfg, quiet_pass=True)
    print(report, file=sys.stderr)
    return 2 if sensors.blocking(results) else 0


if __name__ == "__main__":
    buf = io.StringIO()
    with redirect_stdout(buf):  # keep stdout clean: Claude Code parses it as JSON
        code = main()
    sys.exit(code)
