#!/usr/bin/env python3
"""Static checks for the Lexipolis support site (stdlib only, Python 3.9+).

Usage: site_check.py <check> [file ...]
Checks:
  html     well-formed HTML5, duplicate ids/attributes, img alt, required head
           elements, bilingual structure of hand-written pages
  links    internal links, assets and #fragments resolve (incl. absolute URLs
           of this site and /lexipolis-support/ root-relative paths)
  deploy   every site file is copied by .github/workflows/pages.yml; the
           store-listing pages exist
  privacy  no external scripts/styles/fonts/images/iframes, no trackers,
           no storage/network APIs in scripts
  dialect  Serbian text in hand-written pages is ekavian (no ijekavian or
           Croatian-only forms)
  parity   a change to one language of a hand-written page also changes the
           other (vs HEAD)                                     [exit 2 = warn]
  policy   privacy/terms: Serbian and English effective dates agree (exit 1);
           content changed but the date did not            [exit 2 = warn]

Without files, a check covers every site file (tracked and untracked).
Output: `path:line: rule — message` lines, then one summary line.
Exit 0 clean, 1 findings, 2 warnings only, 3 could not check.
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
STORE_PAGES = ["index.html", "support/index.html", "privacy/index.html"]
POLICY_PAGES = ["privacy/index.html", "terms/index.html"]
NON_SITE = (".github/", ".harness/", ".claude/", "README.md", "CLAUDE.md", "AGENTS.md",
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
# Ijekavian / Croatian-only stems; the site's Serbian is ekavian (pre, vreme, provera, uvek).
IJEKAVIAN = re.compile(
    r"\b(?:prije|poslije|uvijek|vrijem\w*|mjest\w*|mjesec\w*|"
    r"rijek\w*|rije[čc]\w*|rje[čc]\w*|provjer\w*|lijep\w*|cijel\w*|cjel\w*|cijen\w*|"
    r"cjen\w*|ocjen\w*|bijel\w*|svijet\w*|snijeg\w*|mlijek\w*|djec\w*|dijete|djete\w*|"
    r"vidje\w*|htje\w*|željet\w*|razumje\w*|sje[tv]\w*|primjer\w*|mjer\w*|smjer\w*|"
    r"promijen\w*|izmijen\w*|mijenj\w*|zamjen\w*|vrijed\w*|vjer\w*|vje[žs]\w*|pjes\w*|"
    r"sljede\w*|slijed\w*|nedjelj\w*|obavijest\w*|bilješk\w*|tjed\w*|tisuć\w*|dio|"
    r"zrakoplov\w*|glazb\w*|sveučiliš\w*|sjever\w*|bijes\w*|cvijet\w*|zvijezd\w*|"
    r"dje[lt]\w*|odje\w*|uspje\w*|vijest\w*|pobje\w*|prijevod\w*)\b",
    re.I)
EN_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
             "september", "october", "november", "december"]
SR_MONTHS = ["januara", "februara", "marta", "aprila", "maja", "juna", "jula", "avgusta",
             "septembra", "oktobra", "novembra", "decembra"]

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


def is_generated(path: str) -> bool:
    return path.startswith("rules/") or path == "404.html"


def is_handwritten_page(path: str) -> bool:
    return path.endswith(".html") and not is_generated(path)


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
        if is_handwritten_page(f):
            if page.html_lang != "sr-Latn":
                out.append((f, 1, "page-language",
                            f'hand-written pages are Serbian (Latin) first: <html lang="sr-Latn">, found {page.html_lang!r}'))
            if len(page.en_sections) != 1:
                out.append((f, page.en_sections[1] if len(page.en_sections) > 1 else 1, "bilingual-page",
                            f'expected exactly one <section class="lang" lang="en">, found {len(page.en_sections)}'))
            out += check_page_metadata(f, page)
    return out


def check_page_metadata(f: str, page: "Page") -> List[Finding]:
    """Search and social metadata every hand-written page carries."""
    out: List[Finding] = []
    url = SITE_URL + (f[:-len("index.html")] if f.endswith("index.html") else f)
    description = page.metas.get("description", (1, ""))
    if not 120 <= len(description[1].strip()) <= 155:
        out.append((f, description[0], "meta-description",
                    f"description is {len(description[1].strip())} characters; write 120–155"))
    if not page.canonical:
        out.append((f, 1, "canonical", f'<link rel="canonical" href="{url}"> is missing'))
    elif page.canonical[1] != url:
        out.append((f, page.canonical[0], "canonical", f"canonical is '{page.canonical[1]}', expected '{url}'"))
    for key in ("og:type", "og:site_name", "og:title", "og:description", "og:url", "og:image",
                "og:image:alt", "twitter:card"):
        if not page.metas.get(key, (0, ""))[1].strip():
            kind = "name" if key.startswith("twitter") else "property"
            out.append((f, 1, "social-meta", f'<meta {kind}="{key}"> is missing or empty'))
    og_url = page.metas.get("og:url")
    if og_url and og_url[1] and og_url[1] != url:
        out.append((f, og_url[0], "social-meta", f"og:url is '{og_url[1]}', expected '{url}'"))
    og_image = page.metas.get("og:image")
    if og_image and og_image[1] and not og_image[1].startswith("https://"):
        out.append((f, og_image[0], "social-meta", "og:image must be an absolute https URL or no preview renders"))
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


def check_dialect(files: List[str]) -> List[Finding]:
    out: List[Finding] = []
    for f in (x for x in files if is_handwritten_page(x)):
        for line, lang, text in parse(f).text:
            if not lang.startswith("sr"):
                continue
            for off, tline in enumerate(text.split("\n")):
                for m in IJEKAVIAN.finditer(tline):
                    out.append((f, line + off, "ijekavian",
                                f"'{m.group(0)}' is ijekavian or Croatian-only; the Serbian text is ekavian"))
    return out


def changed_lines(path: str) -> Optional[Set[int]]:
    """New-side line numbers changed vs HEAD (staged + unstaged); None when untracked/no git."""
    if git(["ls-files", "--error-unmatch", path]) is None:
        return None
    diff = git(["diff", "HEAD", "-U0", "--no-color", "--no-ext-diff", "--", path]) or ""
    lines: Set[int] = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        start, count = int(m.group(1)), int(m.group(2) or "1")
        lines.update(range(start, start + count) if count else [start])
    return lines


def regions(path: str) -> Tuple[Set[int], Set[int]]:
    """(Serbian lines, English lines) inside <main> of a hand-written page."""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    sr: Set[int] = set()
    en: Set[int] = set()
    in_main = in_en = False
    for no, line in enumerate(lines, 1):
        if "<main" in line:
            in_main = True
        if in_main and re.search(r'<section[^>]*lang="en"', line):
            in_en = True
        if in_main:
            (en if in_en else sr).add(no)
        if in_en and "</section>" in line:
            in_en = False
        if "</main>" in line:
            in_main = False
    return sr, en


def check_parity(files: List[str]) -> List[Finding]:
    out: List[Finding] = []
    for f in (x for x in files if is_handwritten_page(x)):
        changed = changed_lines(f)
        if not changed:
            continue
        sr, en = regions(f)
        in_sr, in_en = sorted(changed & sr), sorted(changed & en)
        if in_sr and not in_en:
            out.append((f, in_sr[0], "one-language-change",
                        "the Serbian text changed but the English section did not"))
        elif in_en and not in_sr:
            out.append((f, in_en[0], "one-language-change",
                        "the English section changed but the Serbian text did not"))
    return out


def effective_dates(path: str) -> Tuple[Optional[Tuple[int, str]], Optional[Tuple[int, str]]]:
    sr = en = None
    for no, line in enumerate((ROOT / path).read_text(encoding="utf-8").splitlines(), 1):
        m = re.search(r"Važi od (\d{1,2})\. (\w+) (\d{4})", line)
        if m and m.group(2).lower() in SR_MONTHS:
            sr = (no, f"{m.group(3)}-{SR_MONTHS.index(m.group(2).lower()) + 1:02d}-{int(m.group(1)):02d}")
        # "Effective 8 November 2026" or "Effective November 5, 2026"
        m = re.search(r"Effective (?:(\d{1,2}) ([A-Za-z]+)|([A-Za-z]+) (\d{1,2}),) (\d{4})", line)
        if m:
            day, month = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            if month.lower() in EN_MONTHS:
                en = (no, f"{m.group(5)}-{EN_MONTHS.index(month.lower()) + 1:02d}-{int(day):02d}")
    return sr, en


def check_policy(files: List[str]) -> Tuple[List[Finding], List[Finding]]:
    errors: List[Finding] = []
    warnings: List[Finding] = []
    for f in (x for x in files if x in POLICY_PAGES):
        sr, en = effective_dates(f)
        if not sr or not en:
            errors.append((f, 1, "effective-date",
                           "needs both 'Važi od D. mesec YYYY.' and 'Effective D Month YYYY.'"))
            continue
        if sr[1] != en[1]:
            errors.append((f, en[0], "effective-date",
                           f"Serbian date {sr[1]} (line {sr[0]}) and English date {en[1]} differ"))
        # Only the visible policy text counts; <head> metadata edits need no new date.
        sr_lines, en_lines = regions(f)
        changed = (changed_lines(f) or set()) & (sr_lines | en_lines)
        if changed and not ({sr[0], en[0]} & changed):
            warnings.append((f, sr[0], "date-not-updated",
                             "the policy text changed but its effective date did not"))
    return errors, warnings


def main(argv: List[str]) -> int:
    checks = {"html", "links", "deploy", "privacy", "dialect", "parity", "policy"}
    if not argv or argv[0] not in checks:
        print(__doc__, file=sys.stderr)
        return 3
    check, args = argv[0], argv[1:]
    files = [rel(ROOT / a) if not Path(a).is_absolute() else rel(Path(a)) for a in args] or site_files()
    files = [f for f in files if (ROOT / f).is_file() and not f.startswith(NON_SITE)]
    warnings: List[Finding] = []
    try:
        if check == "policy":
            findings, warnings = check_policy(files)
        else:
            findings = {"html": check_html, "links": check_links, "deploy": check_deploy,
                        "privacy": check_privacy, "dialect": check_dialect,
                        "parity": check_parity}[check](files)
        if check == "parity":
            findings, warnings = [], findings
    except (OSError, LookupError, UnicodeDecodeError) as exc:
        print(f"site_check {check}: could not check — {exc}")
        return 3
    for path, line, rule, msg in findings + warnings:
        print(f"{path}:{line}: {rule} — {msg}")
    total = len(findings) + len(warnings)
    print(f"site_check {check}: {total} finding(s) in {len({f[0] for f in findings + warnings})} file(s), "
          f"{len(files)} file(s) checked")
    return 1 if findings else (2 if warnings else 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
