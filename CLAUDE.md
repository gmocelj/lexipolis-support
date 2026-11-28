# Lexipolis support site

The Lexipolis website on GitHub Pages (https://gmocelj.github.io/lexipolis-support/), published by
`.github/workflows/pages.yml` on every push to `main`. Static HTML, no build step, no trackers.

- **Everything here is generated — do not edit site files by hand.** Home, support, rules, privacy,
  terms, the landing pages, `404.html`, `style.css`, `site.js` and `assets/` come from the Lexipolis
  app repo (`../Lexipolis`): `python3 tool/help/export_rules.py --output <dir>`, then replace the site
  files here with the output. Sources there: `tool/help/site/<locale>.json` (home, support),
  `tool/help/site/legal/*.html` (privacy, terms), `assets/help/rules/<locale>.json` (rules),
  `lib/l10n/app_*.arb` (button names and settings paths), `tool/help/site_pages.py` (layout, CSS).
- Export from the app repo's **committed** state: the site must describe the app as committed, not
  work in progress there (`site-sync` checks against `HEAD`).
- 11 languages (`sr-Latn`, `sr-Cyrl`, `hr`, `bs`, `cnr`, `en`, `ru`, `es`, `sl`, `mk`, `de`) at
  `/<locale>/`, `/support/<locale>/`, `/rules/<locale>/`. Privacy and terms exist in `sr-Latn` and
  `en` only. `/`, `/support/`, `/privacy/`, `/terms/`, `/rules/` are English landings that switch to
  the browser's language — the App Store, Google Play and the app link to them: never move them.
- The workflow publishes only the entries in its `cp -R … _site/` line; a new top-level folder in
  the export (e.g. a new language) needs an entry there.

## Quality harness

This repo has deterministic quality sensors in `.harness/` (details: `.harness/README.md`).

- After each file edit a hook checks that file (HTML structure, links, privacy); findings appear right after the edit.
- Before you finish, a Stop hook runs the turn-tier sensors (also the deploy list and `site-sync`:
  the site must equal a fresh export of the app repo's `HEAD`). Run them yourself first:
  `python3 .harness/sensors.py run` (`--tier commit` before committing adds the gitleaks secret scan).
- Never make a sensor green by weakening it: no edits to `.harness/`, the workflow or generated files
  unless the user asked. If you believe a finding is wrong, say so in your answer.
- "Could not check" is not a pass: if a sensor could not run (e.g. `site-sync` without the app repo
  at `../Lexipolis` or `$LEXIPOLIS_APP_DIR`), say which and why.
- Sensors do not know whether the text matches the app. Content checks (descriptions, ekavian
  Serbian, legal dates, app labels) run in the app repo's exporter and its tests.
- Deeper review before pushing: `/harness-review`.
