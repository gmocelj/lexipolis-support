# Quality harness

Guides and sensors that give coding agents (and humans) fast feedback on whether a change to this
site is good. Set up by the `agent-feedback-sensors-setup` skill on 2026-11-28; re-run it in audit
mode to review or extend. Not deployed: the Pages workflow copies only the site entries.

## What runs when

| Tier | Trigger | Sensors |
|---|---|---|
| edit | after every agent file edit (Claude Code PostToolUse hook) | site-html, site-links, site-privacy, serbian-ekavian (edited file only) |
| turn | before the agent finishes (Stop hook) · `python3 .harness/sensors.py run` | site-html, site-links, site-deploy, site-privacy, serbian-ekavian, bilingual-parity (warn), policy-date, rules-sync, suppressions, protected-config (warn) |
| commit | git pre-commit · `python3 .harness/sensors.py run --tier commit` | everything in turn + secrets (gitleaks, staged) |
| review | `/harness-review` (inferential, fresh-context reviewer) | — |

Measured on 2026-11-28: each `site_check.py` check ≈ 0.05 s, rules-sync ≈ 0.1 s, the whole turn
tier 0.75 s, the commit tier 0.8 s. First run on the whole site: 0 findings (strict, no baseline).

### Sensors

- `site-html` — `tools/site_check.py html`: unclosed/stray tags, duplicate ids/attributes, `img` alt,
  `lang`/charset/viewport/title; hand-written pages are `sr-Latn` with exactly one English section
  and carry a 120–155 character description, a self-referencing canonical, og:* tags with an absolute
  `og:image` and `twitter:card` (added 2026-11-28 with the SEO pass).
- `site-links` — `site_check.py links`: relative links, assets and `#fragments` resolve; absolute
  URLs of this site and `/lexipolis-support/…` paths map to local files; other root-relative links fail.
- `site-deploy` — `site_check.py deploy`: every site file is in the workflow's `cp -R … _site/` line;
  `index.html`, `support/`, `privacy/` (store listing URLs) exist.
- `site-privacy` — `site_check.py privacy`: no external scripts/styles/images/iframes, tracker or
  web-font domains, storage/network APIs in scripts.
- `serbian-ekavian` — `site_check.py dialect`: ijekavian/Croatian-only word list (≈60 stems) in the
  Serbian text of hand-written pages. Extend the list in `IJEKAVIAN` when a form slips through.
- `bilingual-parity` (warn) — `site_check.py parity`: a page's Serbian part changed vs HEAD but its
  English section did not, or the reverse.
- `policy-date` — `site_check.py policy`: Serbian and English effective dates of privacy/terms agree
  (blocks); text inside `<main>` changed but date did not (warn; `<head>` edits do not count).
  Accepts "8 November 2026" and "November 5, 2026".
- `rules-sync` — `tools/rules_sync.py`: runs the app's `tool/help/export_rules.py` into a temp dir and
  compares with `rules/` and `404.html`. Runs only when those change. App repo: `$LEXIPOLIS_APP_DIR`,
  default `../Lexipolis`; without it the sensor reports "could not check".
- `suppressions`, `protected-config` — runner builtins (anti-gaming). Protected: `.harness/**`,
  `.claude/settings.json`, `rules/**`, `404.html`, `.github/workflows/**`.
- `secrets` — `gitleaks git --staged --redact -v` (gitleaks 8.30.1 from Homebrew).

## Commands

```bash
python3 .harness/sensors.py list                 # configured sensors
python3 .harness/sensors.py run [--tier T]       # run; --sensor ID for one; --scope all for everything
python3 .harness/sensors.py changed              # what counts as changed
python3 .harness/sensors.py doctor               # every sensor command resolves
python3 .harness/sensors.py report --days 30     # which sensors fire, never fire, are slow or noisy
python3 .harness/tools/site_check.py <check> [file…]   # a check directly
python3 -m unittest discover -s .harness/tests   # regression tests for site_check.py (run after editing it)
```

Escape hatches: `HARNESS_DISABLE=1` disables all hooks; `git commit --no-verify` skips pre-commit.

The git hook is enabled per clone (git config is not committed):
`git config core.hooksPath .harness/hooks`.

## Files

- `sensors.json` — the sensors (fields documented in the skill's `sensors.example.json`).
- `hooks/` — Claude Code hooks (`post_edit.py`, `stop.py`, `guard.py`) and the git `pre-commit`.
- `tools/site_check.py`, `tools/rules_sync.py` — this site's checks (Python 3.9+ stdlib only).
- `state/` — history, last logs, fingerprints (gitignored).

## Decisions (2026-11-28)

- Scope: team — `.harness/`, `.claude/settings.json`, `.claude/skills/`, `CLAUDE.md` are meant to be committed.
- Feedback: PostToolUse edit hook, Stop hook, git pre-commit (via `core.hooksPath`). No SubagentStop.
- Guard: `ask` — edits to generated rules, the workflow and the harness need the user's approval.
- Legacy policy: strict — the first full run found nothing, so there is no baseline.
- Installed: nothing. Uses system `python3` (3.9), Homebrew `gitleaks`, and the app repo's exporter (read-only).
- Extras chosen: rules-sync against `../Lexipolis`. Declined: local SonarQube; silencing the `impl`
  plugin's Stop hook for this repo (it asks for tests when `.js`/`.py` files change — expect it on
  `rules/rules.js` and `.harness/*.py` changes).
- Assumptions: the ijekavian word list; parity and missing date bump are warnings, not blocks.
- Not covered / known gaps:
  - whether the text matches the app's real behaviour — human, or `/harness-review`;
  - layout on phones for hand-written pages (no browser check; the app's `check_web.mjs` covers only
    the generated rules, which `rules-sync` keeps identical to what it tested);
  - formatting and CSS lint (no tool in use; adding a formatter would rewrite every page);
  - live URLs returning 200 (the app's `scripts/submit_ios.sh` checks that before submission);
  - CI: nothing runs before deploy. Possible step: `python3 .harness/sensors.py run --tier commit --scope all`
    — `rules-sync` would report "could not check" there (no app repo) and block; needs a decision.
