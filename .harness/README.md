# Quality harness

Guides and sensors that give coding agents (and humans) fast feedback on whether a change to this
site is good. Set up by the `agent-feedback-sensors-setup` skill on 2026-11-28; re-run it in audit
mode to review or extend. Not deployed: the Pages workflow copies only the site entries.

## What runs when

Since 2026-11-28 (localized site) every site file is generated in the app repo; the sensors here
check the published result. Content checks (descriptions, ekavian Serbian, legal effective dates,
app labels, links between languages) moved into the app repo's exporter and its tests
(`tool/help/export_rules.py`, `tool/help/test_export_rules.py`, `tool/help/check_web.mjs`).

| Tier | Trigger | Sensors |
|---|---|---|
| edit | after every agent file edit (Claude Code PostToolUse hook) | site-html, site-links, site-privacy (edited file only) |
| turn | before the agent finishes (Stop hook) · `python3 .harness/sensors.py run` | site-html, site-links, site-deploy, site-privacy, site-sync, suppressions, protected-config (warn) |
| commit | git pre-commit · `python3 .harness/sensors.py run --tier commit` | everything in turn + secrets (gitleaks, staged) |
| review | `/harness-review` (inferential, fresh-context reviewer) | — |

Each `site_check.py` check takes ≈ 0.05–0.1 s on the 54 site files; `site-sync` ≈ 0.3 s.

### Sensors

- `site-html` — `tools/site_check.py html`: unclosed/stray tags, duplicate ids/attributes, `img` alt,
  `lang`/charset/viewport/title.
- `site-links` — `site_check.py links`: relative links, assets, `og:image`/`og:url` and `#fragments`
  resolve; absolute URLs of this site and `/lexipolis-support/…` paths map to local files; other
  root-relative links fail.
- `site-deploy` — `site_check.py deploy`: every site file is in the workflow's `cp -R … _site/` line;
  `/`, `support/`, `privacy/`, `terms/` (linked from the stores and the app) exist.
- `site-privacy` — `site_check.py privacy`: no external scripts/styles/images/iframes, tracker or
  web-font domains, storage/network APIs in scripts.
- `site-sync` — `tools/site_sync.py`: exports the app repo's committed `HEAD` (via `git archive`,
  `$LEXIPOLIS_APP_REF` for another ref, `worktree` for uncommitted work) into a temp dir and compares
  every site file. App repo: `$LEXIPOLIS_APP_DIR`, default `../Lexipolis`; without it the sensor
  reports "could not check".
- `suppressions`, `protected-config` — runner builtins (anti-gaming). Protected: `.harness/**`,
  `.claude/settings.json`, `.github/workflows/**` and every generated file (`**/*.html`, `style.css`,
  `site.js`, `assets/**`, `rules/**`).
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
- `tools/site_check.py`, `tools/site_sync.py` — this site's checks (Python 3.9+ stdlib only).
- `state/` — history, last logs, fingerprints (gitignored).

## Decisions (2026-11-28)

- Scope: team — `.harness/`, `.claude/settings.json`, `.claude/skills/`, `CLAUDE.md` are meant to be committed.
- Feedback: PostToolUse edit hook, Stop hook, git pre-commit (via `core.hooksPath`). No SubagentStop.
- Guard: `ask` — edits to generated rules, the workflow and the harness need the user's approval.
- Legacy policy: strict — the first full run found nothing, so there is no baseline.
- Installed: nothing. Uses system `python3` (3.9), Homebrew `gitleaks`, and the app repo's exporter (read-only).
- Extras chosen: sync against `../Lexipolis` (since 2026-11-28 the whole site, from the app's `HEAD`). Declined: local SonarQube; silencing the `impl`
  plugin's Stop hook for this repo (it asks for tests when `.js`/`.py` files change — expect it on
  `site.js` and `.harness/*.py` changes).
- 2026-11-28: the site became fully generated and localized (11 languages; privacy and terms in
  `sr-Latn` and `en`). The hand-written-page sensors (`serbian-ekavian`, `bilingual-parity`,
  `policy-date`, page metadata) were removed here; their checks now run in the app repo's exporter.
- Not covered / known gaps:
  - whether the text matches the app's real behaviour — human, or `/harness-review`;
  - layout on phones: no browser check here; the app's `check_web.mjs` checks every page and language
    of the export at 390 px, and `site-sync` keeps this repo identical to that export;
  - formatting and CSS lint (no tool in use; adding a formatter would rewrite every page);
  - live URLs returning 200 (the app's `scripts/submit_ios.sh` checks that before submission);
  - CI: nothing runs before deploy. Possible step: `python3 .harness/sensors.py run --tier commit --scope all`
    — `site-sync` would report "could not check" there (no app repo) and block; needs a decision.
