---
name: harness-check
description: Run this site's quality sensors (HTML structure, links, deploy list, no trackers, ekavian Serbian, language parity, policy dates, generated-rules sync, secret scan) and fix what they report. Use before finishing a task, before committing, or when asked to check, verify or validate the site.
argument-hint: "[turn|commit] [--sensor ID]"
---

# Run the harness sensors

The sensors live in `.harness/` (configuration `.harness/sensors.json`, overview `.harness/README.md`).

1. Pick the tier from the argument (default `turn`):
   - `turn` — changed files: HTML structure, links, deploy list, privacy, ekavian, language parity,
     policy dates, generated-rules sync, suppressions, protected files. Under a second.
   - `commit` — everything in turn plus the gitleaks scan of staged changes.
   Add `--scope all` to check the whole site instead of the changed files.
2. Run `python3 .harness/sensors.py run --tier <tier>` (add `--sensor <id>` to re-run one sensor).
3. For each **FAILED** sensor: read the findings and the `→` guidance, fix the cause, re-run that
   sensor only. Full output of a sensor is in the log path it prints.
4. For **COULD NOT CHECK**: find out why. `rules-sync` needs the Lexipolis app repo at `../Lexipolis`
   or `$LEXIPOLIS_APP_DIR`; `secrets` needs `gitleaks`. Report it — never count it as passed.
5. For **WARNING**: `bilingual-parity` — mirror the change in the other language or say why not;
   `policy-date` — a substantive privacy/terms change needs a new date (ask the user which);
   `protected-config` — mention in your answer that generated files, the workflow or the harness changed.
6. Repeat until nothing blocking remains or you hit something you should not change alone.

Rules:
- Do not silence findings (checker edits, config edits, hand-edited generated files) unless the
  user asked. If a finding is a false positive (e.g. a proper name flagged as ijekavian), keep the
  text and explain why in your answer.
- Pre-existing failures outside your change: do not fix unasked; report them as pre-existing.
- Report: the tier run, what failed and what you changed, what could not be checked, and what the
  sensors cannot know (whether the text matches what the app actually does).
