# Lexipolis support site

Static HTML/CSS for the Lexipolis app's home, support FAQ, privacy policy, terms and rules,
published to GitHub Pages (https://gmocelj.github.io/lexipolis-support/) by
`.github/workflows/pages.yml` on every push to `main`. No build step, no npm, no trackers.

- **Hand-written:** `index.html`, `support/`, `privacy/`, `terms/`, `style.css`. Serbian (Latin,
  **ekavian**) first, then one `<section class="lang" lang="en">` with the English version.
  Change both languages together.
- **Generated — do not edit:** `rules/**` and `404.html` come from the Lexipolis app repo
  (`assets/help/rules/*.json` → `python3 tool/help/export_rules.py --output <dir>`, then copy
  `rules/` and `404.html` here). Content changes to the rules belong in the app repo.
- `support/` and `privacy/` URLs are in the App Store and Google Play listings: never move or rename them.
- The workflow publishes only the entries in its `cp -R … _site/` line; a new top-level page needs one.
- Site text describes app behaviour (versions, buttons, limits). State only what the app does;
  if unsure, ask instead of guessing.
- Changing the privacy policy or terms: update the effective date in both languages.

## Quality harness

This repo has deterministic quality sensors in `.harness/` (details: `.harness/README.md`).

- After each file edit a hook checks that file (HTML structure, links, privacy, ekavian Serbian); findings appear right after the edit. Fix them before moving on.
- Before you finish, a Stop hook runs the turn-tier sensors (also links, deploy list, language parity,
  policy dates, generated-rules sync). Run them yourself first: `python3 .harness/sensors.py run`
  (`--tier commit` before committing adds the gitleaks secret scan).
- Never make a sensor green by weakening it: no edits to `.harness/`, the workflow or generated files
  unless the user asked; no new `stylelint-disable`-style comments. If you believe a finding is wrong, say so in your answer.
- "Could not check" is not a pass: if a sensor could not run (e.g. `rules-sync` without the app repo
  at `../Lexipolis` or `$LEXIPOLIS_APP_DIR`), say which and why.
- Sensors do not know the intent or whether the text matches the app. Check the result against the task and say what you could not verify.
- Deeper review before pushing: `/harness-review`.
