---
name: harness-review
description: Inferential review of the current change to the Lexipolis support site by a fresh-context reviewer — intent fit, accuracy against the app, the 11 languages saying the same thing, ekavian Serbian, privacy promises. Use before pushing, after a larger content change, or periodically on a page to catch drift.
argument-hint: "[diff (default) | page <path>]"
---

# Inferential review (LLM-as-judge sensor)

Computational sensors (`/harness-check`) run first; this review covers what they cannot see.
It is slower and non-deterministic: treat findings as leads to verify, not verdicts.

## 1. Gather the material

- Mode `diff` (default): `git diff HEAD` plus untracked files (`git ls-files --others --exclude-standard`);
  the task from the conversation.
- Mode `page <path>`: that page, plus the pages that link to it.
- Run `python3 .harness/sensors.py run` first; include its report so the reviewer does not repeat it.
- If the change describes app behaviour and the Lexipolis app repo is available (`../Lexipolis` or
  `$LEXIPOLIS_APP_DIR`), point the reviewer at the relevant app source or `assets/help/rules/en.json`
  so claims can be checked against it.

## 2. Dispatch a reviewer with fresh context

Use the Agent tool (general-purpose type, or whatever reviewer type exists in this session — check the
list; do not assume one). Give it the material and these criteria, and ask for findings only:

PROJECT CRITERIA:
- The site is generated from the Lexipolis app repo (`tool/help/site/<locale>.json`, `tool/help/site/legal/*.html`,
  `assets/help/rules/<locale>.json`, `tool/help/site_pages.py`): review the sources there, not only the HTML.
- Accuracy: every statement about the app (buttons, screen names, limits, versions, platforms, languages,
  what data leaves the device) matches the app as committed; no feature the app lacks or has not released.
- Languages: all 11 versions of home and support say the same thing — same facts, numbers, steps and
  caveats; each reads naturally in its language (sr-Latn ekavian; hr, bs, cnr ijekavian; quotes per language).
- Privacy and terms (sr-Latn and en only): no new promise the app cannot keep; ML Kit/SDK disclosure,
  WebSocket-without-TLS statement and the effective date stay correct and equal in both languages.
- Structure: `/`, `/support/`, `/privacy/`, `/terms/`, `/rules/` keep working (stores and the app link to
  them); the language picker offers every language a page exists in.
- Plain HTML/CSS, no trackers, no external resources, readable on a 390 px phone screen, light and dark.

GENERAL CRITERIA:
1. Intent: does the change do what was asked — no more, no less? Any misread requirement?
2. Consistency: the same fact stated differently on two pages (support vs home vs rules).
3. Over-engineering: markup, styles or scripts the page does not need.

Output format per finding: `path:line — [category] [high|medium|low confidence] finding — suggested fix`.
Say "no findings" for a category rather than inventing one.

## 3. Use the result

- Verify each finding yourself against the files before acting; drop the ones that do not hold.
- For high-stakes changes (privacy policy, terms) run the review a second time and merge.
- Fix confirmed issues, then re-run `/harness-check`.
- Recurring findings are harness gaps: propose a computational check in `.harness/tools/site_check.py`
  or a line in CLAUDE.md so the same issue is caught earlier next time.
