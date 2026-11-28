#!/usr/bin/env python3
"""Static checks for the generated Lexipolis website (stdlib only, Python 3.9+).

Usage: site_check.py <check> [file ...]
Checks:
  html     well-formed HTML5, duplicate ids/attributes, img alt, required head elements
  links    internal links, assets and #fragments resolve (incl. absolute URLs of this
           site and /lexipolis-support/ root-relative paths)
  deploy   every site file is copied by .github/workflows/pages.yml; the pages linked
           from the stores and the app exist
  privacy  no external scripts/styles/fonts/images/iframes, no trackers, no storage or
           network APIs in scripts

The content checks (descriptions, ekavian Serbian, legal effective dates, app labels)
run in the app repo's exporter, next to the sources. Without files, a check covers
every site file (tracked and untracked).
Output: `path:line: rule — message` lines, then one summary line.
Exit 0 clean, 1 findings, 3 could not check.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urlsplit

ROOT = Path(os.environ.get("HARNESS_ROOT") or Path(__file__).resolve().parents[2]).resolve()
SITE_URL = "https://gmocelj.github.io/lexipolis-support/"
BASE_PATH = "/lexipolis-support/"
WORKFLOW = ".github/workflows/pages.yml"
STORE_PAGES = ["index.html", "support/index.html", "privacy/index.html", "terms/index.html"]
NON_SITE = (".github/", ".harness/", ".claude/", ".playwright-mcp/", "README.md", "CLAUDE.md", "AGENTS.md",
            ".gitignore", ".gitattributes")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
OPTIONAL_END = {"p", "li", "dt", "dd", "option", "optgroup", "tr", "td", "th", "thead",
                "tbody", "tfoot", "colgroup", "caption", "rt", "rp", "html", "head", "body"}
CLOSES_P = {"address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
            "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
            "header", "hr", "main", "nav", "ol", "p", "pre", "section", "table", "ul"}
LINK_ATTRS = {"a": "href", "link": "href", "script": "src", "img": "src", "source": "src",
              "iframe": "src", "video": "src", "audio": "src", "embed": "src", "object": "data"}
SKIP_SCHEMES = ("mailto:", "tel:", "data:")
TRACKERS = re.compile(
    r"google-analytics|googletagmanager|gtag\(|doubleclick|facebook\.net|connect\.facebook|"
    r"hotjar|plausible\.io|matomo|piwik|cloudflareinsights|segment\.(?:io|com)|mixpanel|"
    r"clarity\.ms|fonts\.googleapis|fonts\.gstatic|use\.typekit", re.I)
SCRIPT_APIS = re.compile(
    r"\b(?:fetch\s*\(|XMLHttpRequest|sendBeacon|localStorage|sessionStorage|indexedDB|"
    r"document\.cookie|new\s+WebSocket|new\s+Image\s*\()")
CSS_EXTERNAL = re.compile(r"(?:url\(\s*['\"]?|@import\s+['\"])\s*(?:https?:)?//", re.I)
Finding = Tuple[str, int, str, str]  # path, line, rule, message


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def git(args: List[str]) -> Optional[str]:
    try:
        p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    return p.stdout if p.returncode == 0 else None


def site_files() -> List[str]:
    out = git(["ls-files", "--cached", "--others", "--exclude-standard"])
    if out is None:
        files = [rel(p) for p in ROOT.rglob("*") if p.is_file() and ".git/" not in rel(p)]
    else:
        files = [f for f in out.splitlines() if f]
    return sorted(f for f in files if not f.startswith(NON_SITE) and (ROOT / f).is_file())


class Page(HTMLParser):
    """Collects structure problems, ids, links and per-language text of one page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: List[Tuple[str, int, Optional[str]]] = []  # tag, line, lang
        self.problems: List[Tuple[int, str, str]] = []
        self.ids: Dict[str, int] = {}
        self.links: List[Tuple[int, str, str, Dict[str, str]]] = []  # line, tag, url, attrs
        self.text: List[Tuple[int, str, str]] = []  # line, lang, text
        self.html_lang: Optional[str] = None
        self.head: Set[str] = set()
        self.title = ""
        self.metas: Dict[str, Tuple[int, str]] = {}  # name/property -> (line, content)
        self.canonical: Optional[Tuple[int, str]] = None
        self.en_sections: List[int] = []
        self.inline_scripts: List[Tuple[int, str]] = []
        self.iframes: List[int] = []
        self._in: Optional[str] = None

    def lang(self) -> str:
        for _, _, lang in reversed(self.stack):
            if lang:
                return lang
        return self.html_lang or ""

    def implicit_close(self, tag: str) -> None:
        if tag in CLOSES_P and self.stack and self.stack[-1][0] == "p":
            self.stack.pop()
        if tag == "li" and self.stack and self.stack[-1][0] == "li":
            self.stack.pop()
        if tag in ("dt", "dd") and self.stack and self.stack[-1][0] in ("dt", "dd"):
            self.stack.pop()

    def handle_starttag(self, tag: str, attrs_list: List[Tuple[str, Optional[str]]]) -> None:
        line = self.getpos()[0]
        names = [a for a, _ in attrs_list]
        for dup in sorted({a for a in names if names.count(a) > 1}):
            self.problems.append((line, "duplicate-attribute", f"<{tag}> has attribute '{dup}' twice"))
        attrs = {a: (v or "") for a, v in attrs_list}
        if tag == "html":
            self.html_lang = attrs.get("lang")
        if "id" in attrs:
            if attrs["id"] in self.ids:
                self.problems.append((line, "duplicate-id",
                                      f"id '{attrs['id']}' already used on line {self.ids[attrs['id']]}"))
            else:
                self.ids[attrs["id"]] = line
        if tag == "img" and "alt" not in attrs:
            self.problems.append((line, "img-alt", "<img> without alt (use alt=\"\" for decorative images)"))
        if tag == "meta" and "charset" in attrs:
            self.head.add("charset")
        if tag == "meta" and attrs.get("name") == "viewport":
            self.head.add("viewport")
        if tag == "meta" and (attrs.get("name") or attrs.get("property")):
            key = attrs.get("property") or attrs.get("name") or ""
            self.metas.setdefault(key, (line, attrs.get("content", "")))
            if key in ("og:image", "og:url") and attrs.get("content"):
                self.links.append((line, f"meta {key}", attrs["content"], attrs))
        if tag == "link" and "canonical" in attrs.get("rel", "").split():
            self.canonical = (line, attrs.get("href", ""))
        if tag == "section" and attrs.get("lang") == "en":
            self.en_sections.append(line)
        if tag == "iframe":
            self.iframes.append(line)
        if tag in LINK_ATTRS and attrs.get(LINK_ATTRS[tag]):
            self.links.append((line, tag, attrs[LINK_ATTRS[tag]], attrs))
        if tag in ("script", "title", "style"):
            self._in = tag
        self.implicit_close(tag)
        if tag not in VOID:
            self.stack.append((tag, line, attrs.get("lang")))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        line = self.getpos()[0]
        if tag in ("script", "title", "style"):
            self._in = None
        if tag in VOID:
            return
        open_tags = [t for t, _, _ in self.stack]
        if tag not in open_tags:
            if tag not in OPTIONAL_END:
                self.problems.append((line, "stray-end-tag", f"</{tag}> closes nothing that is open"))
            return
        while self.stack:
            top, top_line, _ = self.stack.pop()
            if top == tag:
                return
            if top not in OPTIONAL_END:
                self.problems.append((top_line, "unclosed-tag",
                                      f"<{top}> is not closed before </{tag}> on line {line}"))

    def handle_data(self, data: str) -> None:
        line = self.getpos()[0]
        if self._in == "title":
            self.title += data
        elif self._in == "script":
            if data.strip():
                self.inline_scripts.append((line, data))
        elif self._in != "style" and data.strip():
            self.text.append((line, self.lang(), data))

    def finish(self) -> None:
        self.close()
        for tag, line, _ in self.stack:
            if tag not in OPTIONAL_END:
                self.problems.append((line, "unclosed-tag", f"<{tag}> is never closed"))


_cache: Dict[str, Page] = {}


def parse(path: str) -> Page:
    if path not in _cache:
        page = Page()
        page.feed((ROOT / path).read_text(encoding="utf-8"))
        page.finish()
        _cache[path] = page
    return _cache[path]


def check_html(files: List[str]) -> List[Finding]:
    out: List[Finding] = []
    for f in (x for x in files if x.endswith(".html")):
        page = parse(f)
        out += [(f, ln, rule, msg) for ln, rule, msg in page.problems]
        if not page.html_lang:
            out.append((f, 1, "html-lang", "<html> needs a lang attribute"))
        for need, msg in (("charset", '<meta charset="utf-8"> is missing'),
                          ("viewport", "<meta name=\"viewport\"> is missing")):
            if need not in page.head:
                out.append((f, 1, f"head-{need}", msg))
        if not page.title.strip():
            out.append((f, 1, "head-title", "<title> is missing or empty"))
    return out


def resolve_target(src: str, url: str) -> Tuple[Optional[str], str, Optional[str]]:
    """(repo path or None if external/skipped, fragment, problem)."""
    if url.startswith(SITE_URL):
        url = BASE_PATH + url[len(SITE_URL):]
    if url.startswith(SKIP_SCHEMES) or re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) or url.startswith("//"):
        if url.lower().startswith("javascript:"):
            return None, "", "javascript: URLs are not allowed"
        return None, "", None
    parts = urlsplit(url)
    path = unquote(parts.path)
    if path.startswith("/"):
        if not path.startswith(BASE_PATH):
            return None, "", (f"root-relative '{url}' leaves the Pages base path; use a relative link "
                              f"or start it with {BASE_PATH}")
        target = path[len(BASE_PATH):]
    elif path == "":
        target = src
    else:
        target = (Path(src).parent / path).as_posix()
        norm: List[str] = []
        for part in target.split("/"):
            if part == "..":
                if not norm:
                    return None, "", f"'{url}' points above the site root"
                norm.pop()
            elif part not in (".", ""):
                norm.append(part)
        target = "/".join(norm) + ("/" if path.endswith("/") and norm else "")
    if target == "" or target.endswith("/") or (ROOT / target).is_dir():
        target = (target.rstrip("/") + "/index.html").lstrip("/")
    return target, parts.fragment, None


def check_links(files: List[str]) -> List[Finding]:
    out: List[Finding] = []
    for f in (x for x in files if x.endswith(".html")):
        for line, tag, url, attrs in parse(f).links:
            target, fragment, problem = resolve_target(f, url)
            if problem:
                out.append((f, line, "link-target", problem))
                continue
            if target is None:
                continue
            if not (ROOT / target).is_file():
                out.append((f, line, "broken-link", f"<{tag}> '{url}' → {target} does not exist"))
                continue
            if fragment and target.endswith(".html") and fragment not in parse(target).ids:
                out.append((f, line, "broken-fragment", f"'{url}': no id=\"{fragment}\" in {target}"))
    return out


def deploy_entries() -> Tuple[List[str], int]:
    lines = (ROOT / WORKFLOW).read_text(encoding="utf-8").splitlines()
    for no, line in enumerate(lines, 1):
        m = re.search(r"\bcp\s+-R\s+(.+?)\s+_site/?\s*$", line)
        if m:
            return [e.rstrip("/") for e in m.group(1).split()], no
    raise LookupError(f"no 'cp -R … _site/' line in {WORKFLOW}")


def check_deploy(_: List[str]) -> List[Finding]:
    entries, no = deploy_entries()
    out: List[Finding] = []
    for f in site_files():
        if not any(f == e or f.startswith(e + "/") for e in entries):
            out.append((WORKFLOW, no, "not-deployed",
                        f"{f} is a site file but the Pages workflow does not copy it"))
    for e in entries:
        if not (ROOT / e).exists():
            out.append((WORKFLOW, no, "deploy-missing", f"the workflow copies '{e}', which does not exist"))
    for page in STORE_PAGES:
        if not (ROOT / page).is_file():
            out.append((page, 1, "store-page-missing",
                        f"{page} is linked from the App Store / Google Play listing and must exist"))
    return out


def check_privacy(files: List[str]) -> List[Finding]:
    out: List[Finding] = []
    for f in files:
        text = (ROOT / f).read_text(encoding="utf-8", errors="replace") if f.endswith(
            (".html", ".css", ".js")) else ""
        for no, line in enumerate(text.splitlines(), 1):
            m = TRACKERS.search(line)
            if m:
                out.append((f, no, "tracker", f"'{m.group(0)}' — the site promises no trackers or third-party fonts"))
        if f.endswith(".css"):
            for no, line in enumerate(text.splitlines(), 1):
                if CSS_EXTERNAL.search(line):
                    out.append((f, no, "external-resource", "CSS loads a resource from another origin"))
        if f.endswith(".js"):
            for no, line in enumerate(text.splitlines(), 1):
                m = SCRIPT_APIS.search(line)
                if m:
                    out.append((f, no, "script-api", f"'{m.group(0)}' — scripts must not store data or call the network"))
        if f.endswith(".html"):
            page = parse(f)
            for no in page.iframes:
                out.append((f, no, "external-resource", "<iframe> embeds third-party content"))
            for line, tag, url, attrs in page.links:
                if tag == "a":
                    continue
                if re.match(r"^(?:https?:)?//", url) and not url.startswith(SITE_URL):
                    out.append((f, line, "external-resource",
                                f"<{tag}> loads '{url}' from another origin"))
            for line, code in page.inline_scripts:
                for off, sline in enumerate(code.splitlines()):
                    m = SCRIPT_APIS.search(sline)
                    if m:
                        out.append((f, line + off, "script-api",
                                    f"'{m.group(0)}' — scripts must not store data or call the network"))
    return out


def main(argv: List[str]) -> int:
    checks = {"html": check_html, "links": check_links, "deploy": check_deploy, "privacy": check_privacy}
    if not argv or argv[0] not in checks:
        print(__doc__, file=sys.stderr)
        return 3
    check, args = argv[0], argv[1:]
    files = [rel(ROOT / a) if not Path(a).is_absolute() else rel(Path(a)) for a in args] or site_files()
    files = [f for f in files if (ROOT / f).is_file() and not f.startswith(NON_SITE)]
    try:
        findings = checks[check](files)
    except (OSError, LookupError, UnicodeDecodeError) as exc:
        print(f"site_check {check}: could not check — {exc}")
        return 3
    for path, line, rule, msg in findings:
        print(f"{path}:{line}: {rule} — {msg}")
    print(f"site_check {check}: {len(findings)} finding(s) in {len({f[0] for f in findings})} file(s), "
          f"{len(files)} file(s) checked")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
