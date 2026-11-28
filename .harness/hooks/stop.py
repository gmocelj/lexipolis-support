#!/usr/bin/env python3
"""Stop / SubagentStop hook: run the turn-tier sensors before the agent finishes.

- Does nothing when the working tree has no changes, or when the exact same
  change set already passed (fingerprint stored in .harness/state/green.json,
  also written by `sensors.py run` when the agent runs the checks itself).
- On blocking failures it returns {"decision": "block", "reason": <report>},
  so the agent gets one more turn with the findings.
- "Could not check" blocks once, so the agent can either fix the tool problem
  or say in its answer that the check did not run.
- Warnings (severity "warn") block once so the agent sees them and reports them;
  they never require a code change.
- Gives up after `stop_max_blocks` consecutive blocks (default 3) and tells the
  user instead, so a sensor the agent cannot satisfy never loops forever.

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

import sensors  # noqa: E402

STOP_STATE = sensors.STATE_DIR / "stop.json"


def emit(obj: dict) -> None:
    sys.__stdout__.write(json.dumps(obj))
    sys.__stdout__.flush()


def main() -> int:
    if os.environ.get("HARNESS_DISABLE") == "1":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = {}
    active = bool(data.get("stop_hook_active"))
    try:
        cfg = sensors.load_config()
    except sensors.ConfigError as exc:
        if not active:
            emit({"decision": "block",
                  "reason": f"Harness configuration is broken: {exc}. Fix .harness/sensors.json "
                            "or tell the user the sensors could not run."})
        return 0

    fp = sensors.fingerprint()
    changed = sensors.changed_files(cfg, "changed")
    if changed is not None and not changed:
        return 0
    green = sensors.load_json(sensors.GREEN_PATH, {})
    if fp and green.get("fingerprint") == fp:
        return 0

    state = sensors.load_json(STOP_STATE, {})
    blocks = int(state.get("consecutive_blocks", 0)) if active else 0
    max_blocks = int(cfg.get("stop_max_blocks", 3))

    selected = sensors.select_sensors(cfg, "turn", None, None)
    results = sensors.run_sensors(cfg, selected, "changed", trigger="stop")
    failing = [r for r in results if r["status"] == "fail" and r["severity"] == "block"]
    errors = [r for r in results if r["status"] == "error" and r["severity"] == "block"]
    warns = [r for r in results if r["status"] == "warn"]
    report = sensors.format_agent(results, "before finishing", cfg, quiet_pass=True)

    must_block = bool(failing) or (bool(errors) and not active)
    if must_block and blocks < max_blocks:
        sensors.save_json(STOP_STATE, {"consecutive_blocks": blocks + 1, "fingerprint": fp})
        tail = ("Fix the failures above, then finish. If a failure is pre-existing or "
                "you believe a sensor is wrong, say so explicitly in your final answer "
                "instead of silencing it.")
        if errors and not failing:
            tail = ("Some checks could not run. Fix the cause if it is in scope; otherwise "
                    "state in your final answer which checks did not run and why.")
        emit({"decision": "block", "reason": report + "\n\n" + tail})
        return 0

    sensors.save_json(STOP_STATE, {"consecutive_blocks": 0, "fingerprint": fp})
    if not failing and not errors and fp and fp == sensors.fingerprint():
        # Nothing blocking: this change set is done, later Stops skip the run.
        sensors.save_json(sensors.GREEN_PATH, {"fingerprint": fp, "at": sensors.now_iso()})
    if failing or errors:
        # The agent has seen these findings max_blocks times; now the human must know.
        names = ", ".join(r["id"] for r in failing + errors)
        emit({"systemMessage": f"Harness: still failing after {blocks} attempt(s): {names}. "
                               f"Run `python3 .harness/sensors.py run` to see details."})
    elif warns and not active:
        # Warnings never block the work, but the agent (the only consumer) must see them
        # once so it can report them. The green fingerprint above makes the next Stop instant.
        emit({"decision": "block", "reason": report + "\n\nNo failures — only the warnings above. "
              "Do not change code just for them unless they reveal a mistake; mention each one "
              "briefly in your final answer, then finish."})
    return 0


if __name__ == "__main__":
    buf = io.StringIO()
    with redirect_stdout(buf):  # sensor output must not leak into the hook's JSON
        code = main()
    sys.exit(code)
