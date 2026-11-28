"""Regression tests for the site checks: each check fires on a known violation and stays
quiet on a clean page. Run: python3 -m unittest discover -s .harness/tests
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

SUB = "../support/#faq"
PAGE = """<!doctype html>
<html lang="sr-Latn">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Test</title>
  <!--META-->
</head>
<body>
<main class="wrap">
  <h2 id="faq">Česta pitanja</h2>
  <p>Proverite mrežu pre igre. <a href="{link}">FAQ</a></p>
  {extra}
  <section class="lang" lang="en">
    <h2>Support</h2>
    <p>Check the network.</p>
  </section>
</main>
</body>
</html>
"""
WORKFLOW = "      run: |\n          mkdir _site\n          cp -R index.html assets support privacy _site/\n"
SITE = "https://gmocelj.github.io/lexipolis-support/"
DESCRIPTION = "Pomoć za Lexipolis: igra na više telefona preko Wi-Fi mreže ili hotspota, kad se igra ne vidi na listi, različite verzije aplikacije i kontakt."


def metadata(url: str) -> str:
    """The search and social tags check_page_metadata requires, for the page at url."""
    tags = [f'<meta name="description" content="{DESCRIPTION}">',
            f'<link rel="canonical" href="{url}">',
            '<meta property="og:type" content="website">',
            '<meta property="og:site_name" content="Lexipolis">',
            '<meta property="og:title" content="Test">',
            f'<meta property="og:description" content="{DESCRIPTION}">',
            f'<meta property="og:url" content="{url}">',
            f'<meta property="og:image" content="{SITE}assets/og.png">',
            '<meta property="og:image:alt" content="Lexipolis">',
            '<meta name="twitter:card" content="summary_large_image">']
    return "\n  ".join(tags)


class SiteCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write(".github/workflows/pages.yml", WORKFLOW)
        self.write("assets/og.png", "png")
        self.write("index.html", PAGE.format(extra="", link="support/#faq"))
        self.write("support/index.html", PAGE.format(link=SUB, extra=""))
        self.write("privacy/index.html", PAGE.format(link=SUB, extra="")
                   .replace("<h2 id=\"faq\">", "<p class=\"muted\">Važi od 8. novembra 2026.</p><h2 id=\"faq\">")
                   .replace("<h2>Support</h2>", "<p class=\"muted\">Effective 8 November 2026.</p><h2>Support</h2>"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        page_url = SITE + (rel[:-len("index.html")] if rel.endswith("index.html") else rel)
        text = text.replace("<!--META-->", metadata(page_url))
        path.write_text(textwrap.dedent(text), encoding="utf-8")

    def run_check(self, check: str, *files: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, HARNESS_ROOT=str(self.root), GIT_CEILING_DIRECTORIES=str(self.root.parent))
        return subprocess.run([sys.executable, str(TOOLS / "site_check.py"), check, *files],
                              cwd=self.root, env=env, capture_output=True, text=True)

    def assert_fires(self, check: str, rule: str, *files: str) -> None:
        result = self.run_check(check, *files)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f": {rule} — ", result.stdout)

    def test_clean_site_passes_every_check(self) -> None:
        for check in ("html", "links", "deploy", "privacy", "dialect", "policy"):
            with self.subTest(check=check):
                result = self.run_check(check)
                self.assertEqual(result.returncode, 0, result.stdout)

    def test_html_unclosed_duplicate_id_and_alt(self) -> None:
        self.write("support/index.html", PAGE.format(link=SUB, extra='<div id="faq"><img src="x.svg">'))
        out = self.run_check("html").stdout
        for rule in ("unclosed-tag", "duplicate-id", "img-alt"):
            self.assertIn(f": {rule} — ", out)

    def test_html_requires_one_english_section(self) -> None:
        self.write("support/index.html", PAGE.format(link=SUB, extra="").replace('lang="en"', 'lang="de"'))
        self.assert_fires("html", "bilingual-page")

    def test_links_broken_target_fragment_and_root_relative(self) -> None:
        self.write("support/index.html", PAGE.format(link=SUB,
            extra='<a href="../nope/">a</a><a href="../index.html#missing">b</a><a href="/x/">c</a>'))
        out = self.run_check("links").stdout
        self.assertIn("nope/index.html does not exist", out)
        self.assertIn(": broken-fragment — ", out)
        self.assertIn(": link-target — ", out)

    def test_links_accept_own_absolute_url(self) -> None:
        self.write("support/index.html", PAGE.format(link=SUB,
            extra='<a href="https://gmocelj.github.io/lexipolis-support/privacy/">p</a>'))
        self.assertEqual(self.run_check("links").returncode, 0)

    def test_deploy_flags_unlisted_page(self) -> None:
        self.write("terms/index.html", PAGE.format(link=SUB, extra=""))
        self.assert_fires("deploy", "not-deployed")

    def test_privacy_flags_tracker_and_external_script(self) -> None:
        self.write("index.html", PAGE.format(link="support/#faq", extra='<script src="https://www.googletagmanager.com/gtag/js"></script>'))
        out = self.run_check("privacy").stdout
        self.assertIn(": tracker — ", out)
        self.assertIn(": external-resource — ", out)

    def test_dialect_flags_ijekavian_only_in_serbian_text(self) -> None:
        self.write("index.html", PAGE.format(link="support/#faq", extra="<p>Provjerite prije igre.</p>"))
        self.assert_fires("dialect", "ijekavian")
        self.write("index.html", PAGE.format(link="support/#faq", extra="").replace("Check the network.", "Provjerite"))
        self.assertEqual(self.run_check("dialect").returncode, 0)

    def test_policy_dates_must_agree(self) -> None:
        text = (self.root / "privacy/index.html").read_text(encoding="utf-8")
        self.write("privacy/index.html", text.replace("Effective 8 November 2026", "Effective November 9, 2026"))
        self.assert_fires("policy", "effective-date")

    def test_metadata_required_on_handwritten_pages(self) -> None:
        self.write("support/index.html", PAGE.format(link=SUB, extra="").replace("<!--META-->", ""))
        out = self.run_check("html").stdout
        for rule in ("meta-description", "canonical", "social-meta"):
            self.assertIn(f": {rule} — ", out)

    def test_canonical_must_reference_the_page_itself(self) -> None:
        text = PAGE.format(link=SUB, extra="").replace("<!--META-->", metadata(SITE + "privacy/"))
        self.write("support/index.html", text)
        self.assert_fires("html", "canonical")

    def test_og_image_must_exist_and_be_absolute(self) -> None:
        (self.root / "assets/og.png").unlink()
        self.assert_fires("links", "broken-link")
        text = (PAGE.format(link=SUB, extra="").replace("<!--META-->", metadata(SITE + "support/"))
                .replace(f"{SITE}assets/og.png", "../assets/og.png"))
        self.write("support/index.html", text)
        self.assert_fires("html", "social-meta")


if __name__ == "__main__":
    unittest.main()
