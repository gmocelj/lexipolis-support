# Lexipolis — website

Home, support (FAQ), rules, **privacy policy** and **terms of use** for the
[Lexipolis](https://github.com/gmocelj/lexipolis) app, in the app's 11 languages:
Serbian (Latin and Cyrillic), Croatian, Bosnian, Montenegrin, English, Russian, Spanish,
Slovenian, Macedonian and German. Static HTML and CSS without trackers; a small optional
script picks the visitor's language and runs the practice vote in the rules. Deployed to
GitHub Pages by `.github/workflows/pages.yml` on every push to `main`.

| Page | URL |
| ------- | --- |
| Home | https://gmocelj.github.io/lexipolis-support/ |
| Support | https://gmocelj.github.io/lexipolis-support/support/ |
| Rules | https://gmocelj.github.io/lexipolis-support/rules/ |
| Privacy | https://gmocelj.github.io/lexipolis-support/privacy/ |
| Terms | https://gmocelj.github.io/lexipolis-support/terms/ |

These five addresses are English pages that switch to the browser's language; explicit
`/<locale>/`, `/support/<locale>/` and `/rules/<locale>/` links keep their language. Privacy
and terms exist in Serbian (Latin) and English: Serbian Cyrillic, Croatian, Bosnian and
Montenegrin lead to the Serbian text, the other languages to English.

The Support and Privacy URLs are the ones in the App Store and Google Play listings
(`ios/fastlane/metadata/*/support_url.txt` and `privacy_url.txt` in the app repo) and in the
app's Settings. `scripts/submit_ios.sh` refuses to submit if any of them does not return 200.

Contact for users: this repository's Issues.

## Source

Every site file is generated from the Lexipolis app repository — do not edit the HTML here:

```sh
# in the app repo, from committed sources
python3 tool/help/export_rules.py --output <staging-directory>
```

Then replace the site files here with the output (this README, the workflow, `CLAUDE.md`,
`.harness/` and `.claude/` stay). Sources: `tool/help/site/<locale>.json` (home, support),
`tool/help/site/legal/` (privacy, terms), `assets/help/rules/<locale>.json` (rules),
`lib/l10n/app_*.arb` (button names and settings paths) and `tool/help/site_pages.py` (layout,
CSS). `rules/source-manifest.json` records the SHA-256 of every source used. A new top-level
folder in the export (e.g. a new language) also needs an entry in the workflow's `cp -R` line.

The quality checks in `.harness/` (see `.harness/README.md`) confirm the site equals a fresh
export of the app repo's committed `HEAD`, that every link resolves and that nothing loads
from another origin. Google Material icons are included under their Apache 2.0 license in
`rules/icons/LICENSE`.
