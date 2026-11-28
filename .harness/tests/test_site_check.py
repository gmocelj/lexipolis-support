"""Regression tests for the site checks: each check fires on a known violation and stays
quiet on a clean site. Run: python3 -m unittest discover -s .harness/tests
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
SITE = "https://gmocelj.github.io/lexipolis-support/"

PAGE = """<!doctype html>
<html lang="{lang}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Test</title>
  <meta property="og:image" content="{site}assets/og.png">
  <link rel="stylesheet" href="{root}style.css">
</head>
<body>
<main class="wrap">
  <h2 id="faq">Questions</h2>
  <p>Read <a href="{link}">the FAQ</a>.</p>
  {extra}
</main>
</body>
</html>
"""
WORKFLOW = "      run: |\n          mkdir _site\n          cp -R index.html style.css assets en support privacy terms _site/\n"


def page(root: str, link: str, extra: str = "", lang: str = "en") -> str:
    return PAGE.format(root=root, link=link, extra=extra, lang=lang, site=SITE)


class SiteCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write(".github/workflows/pages.yml", WORKFLOW)
        self.write("style.css", "body { color: #000; }\n")
        self.write("assets/og.png", "png")
        self.write("index.html", page("", "support/en/#faq"))
        self.write("en/index.html", page("../", "../support/en/#faq"))
        for p in ("support", "privacy", "terms"):
            self.write(f"{p}/index.html", page("../", "en/#faq"))
            self.write(f"{p}/en/index.html", page("../../", "#faq"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")

    def run_check(self, check: str, *files: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, HARNESS_ROOT=str(self.root), GIT_CEILING_DIRECTORIES=str(self.root.parent))
        return subprocess.run([sys.executable, str(TOOLS / "site_check.py"), check, *files],
                              cwd=self.root, env=env, capture_output=True, text=True)

    def assert_fires(self, check: str, rule: str, *files: str) -> str:
        result = self.run_check(check, *files)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f": {rule} — ", result.stdout)
        return result.stdout

    def test_clean_site_passes_every_check(self) -> None:
        for check in ("html", "links", "deploy", "privacy"):
            with self.subTest(check=check):
                result = self.run_check(check)
                self.assertEqual(result.returncode, 0, result.stdout)

    def test_html_unclosed_duplicate_id_and_alt(self) -> None:
        self.write("support/en/index.html", page("../../", "#faq", '<div id="faq"><img src="x.svg">'))
        out = self.run_check("html").stdout
        for rule in ("unclosed-tag", "duplicate-id", "img-alt"):
            self.assertIn(f": {rule} — ", out)

    def test_html_requires_lang(self) -> None:
        self.write("en/index.html", page("../", "#faq").replace(' lang="en"', ""))
        self.assert_fires("html", "html-lang")

    def test_links_broken_target_fragment_and_root_relative(self) -> None:
        self.write("en/index.html", page("../", "../nope/",
                                         '<a href="../support/en/#missing">b</a><a href="/x/">c</a>'))
        out = self.assert_fires("links", "broken-link")
        self.assertIn("nope/index.html does not exist", out)
        self.assertIn(": broken-fragment — ", out)
        self.assertIn(": link-target — ", out)

    def test_links_accept_own_absolute_and_base_path_urls(self) -> None:
        self.write("en/index.html", page("../", f"{SITE}privacy/en/", '<a href="/lexipolis-support/terms/">t</a>'))
        self.assertEqual(self.run_check("links").returncode, 0)

    def test_og_image_must_exist(self) -> None:
        (self.root / "assets/og.png").unlink()
        self.assert_fires("links", "broken-link")

    def test_deploy_flags_unlisted_language_folder_and_missing_store_page(self) -> None:
        self.write("de/index.html", page("../", "#faq"))
        self.assert_fires("deploy", "not-deployed")
        (self.root / "privacy/index.html").unlink()
        self.assert_fires("deploy", "store-page-missing")

    def test_privacy_flags_tracker_external_script_and_storage(self) -> None:
        self.write("en/index.html", page("../", "#faq", '<script src="https://www.googletagmanager.com/gtag/js"></script>'))
        self.write("site.js", "localStorage.setItem('a', 1);\n")
        out = self.run_check("privacy").stdout
        for rule in ("tracker", "external-resource", "script-api"):
            self.assertIn(f": {rule} — ", out)


if __name__ == "__main__":
    unittest.main()
