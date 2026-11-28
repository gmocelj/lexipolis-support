#!/usr/bin/env python3
"""Harness sensor runner.

Runs the project's deterministic checks (sensors) and reports them in a compact
form written for a coding agent: only what failed, where, and what to do about
it. Humans can read the same output.

Usage (from anywhere inside the repository):

  python3 .harness/sensors.py run [--tier turn|commit|slow] [--only TIER]
                                  [--sensor ID ...] [--scope changed|staged|all]
                                  [--format agent|json] [--quiet-pass]
  python3 .harness/sensors.py edit FILE       per-file checks (PostToolUse hook)
  python3 .harness/sensors.py baseline [--sensor ID ...]
                                              record current counts as accepted debt
  python3 .harness/sensors.py list            configured sensors
  python3 .harness/sensors.py doctor          does every sensor's command resolve?
  python3 .harness/sensors.py rules ID        run one sensor on everything, count findings by rule
  python3 .harness/sensors.py changed         files treated as changed
  python3 .harness/sensors.py report [--days N]
                                              effectiveness report from history

Tiers are cumulative: `--tier commit` runs turn + commit sensors, `--tier slow`
runs everything. `--only` runs exactly one tier.

Statuses: pass, fail, warn, error (could not check), skipped. "error" is never
reported as a pass.

Exit codes for `run`: 0 nothing blocking, 1 a blocking sensor failed or could
not check, 2 configuration problem.

Configuration: .harness/sensors.json (see sensors.example.json).
Standard library only; Python 3.9+.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

HARNESS_DIR = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("HARNESS_ROOT") or HARNESS_DIR.parent).resolve()
CONFIG_PATH = HARNESS_DIR / "sensors.json"
BASELINE_PATH = HARNESS_DIR / "baseline.json"
STATE_DIR = HARNESS_DIR / "state"
HISTORY_PATH = STATE_DIR / "history.jsonl"
LOG_DIR = STATE_DIR / "last"
GREEN_PATH = STATE_DIR / "green.json"

TIER_RANK = {"turn": 1, "commit": 2, "slow": 3}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
DEFAULT_EXCLUDE = [
    "**/node_modules/**", "**/.git/**", "**/bin/**", "**/obj/**", "**/dist/**",
    "**/.next/**", "**/.dart_tool/**", "**/coverage/**", "**/.scannerwork/**",
    "**/.sonarqube/**", ".harness/state/**",
]
DEFAULT_LOCATION_RE = (
    r"(?P<path>[\w./\\@()\[\]+~-]+\.[A-Za-z0-9]+)(?:[:(]\s*(?P<line>\d+))"
)
STATE_PATHSPEC = ":(exclude).harness/state"
GUIDANCE_LINE_RE = re.compile(r"^\s*→")
EXTRA_PATH: List[str] = []  # filled from sensors.json "path"

# Inline suppressions and test-focus markers looked for in added lines.
SUPPRESSION_PATTERNS: List[Tuple[str, str]] = [
    ("suppress", r"eslint-disable"),
    ("suppress", r"@ts-(?:ignore|nocheck|expect-error)"),
    ("suppress", r"stylelint-disable"),
    ("suppress", r"#\s*pragma\s+warning\s+disable"),
    ("suppress", r"SuppressMessage"),
    ("suppress", r"<NoWarn>"),
    ("suppress", r"//\s*ignore(?:_for_file)?\s*:"),
    ("suppress", r"#\s*type:\s*ignore"),
    ("suppress", r"#\s*noqa"),
    ("suppress", r"NOSONAR"),
    ("suppress", r"(?:istanbul|c8|v8)\s+ignore"),
    ("suppress", r"ExcludeFromCodeCoverage"),
    ("suppress", r"coverage:ignore"),
    # Test-framework calls only: Dart's `list.skip(1)` / `EdgeInsets.only(` are not tests.
    ("skip", r"(?<![\w$.])(?:it|test|describe|context|suite)\.skip\s*\("),
    ("skip", r"(?<![\w$.])x(?:it|test|describe)\s*\("),
    ("skip", r"\b(?:Fact|Theory)\s*\([^)]*\bSkip\s*="),
    ("skip", r"\[\s*Ignore\b"),
    ("skip", r"(?<![\w$])skip\s*:\s*(?:true|'|\")"),
    ("focus", r"(?<![\w$.])(?:it|test|describe|context|suite)\.only\s*\("),
    ("focus", r"(?<![\w$.])f(?:it|describe)\s*\("),
    ("focus", r"(?<![\w$])solo\s*:\s*true"),
]
JUSTIFICATION_RE = re.compile(
    r"(?:--\s*\S|because|reason|justif|see\s+#|tracked\s+in|TODO\(|FIXME\()",
    re.IGNORECASE,
)
SUPPRESSION_FILE_EXT = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue",
    ".svelte", ".dart", ".cs", ".razor", ".csproj", ".props", ".targets",
    ".py", ".go", ".java", ".kt", ".swift", ".php", ".rb", ".rs", ".css",
    ".scss",
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    """Translate a path glob with **, *, ? and {a,b} into an anchored regex."""
    i, n, out = 0, len(pattern), []
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "{":
            j = pattern.find("}", i)
            if j == -1:
                out.append(re.escape(c))
            else:
                alts = pattern[i + 1:j].split(",")
                out.append("(?:" + "|".join(re.escape(a) for a in alts) + ")")
                i = j + 1
                continue
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


_GLOB_CACHE: Dict[str, "re.Pattern[str]"] = {}


def matches(path: str, globs: Iterable[str]) -> bool:
    path = path.replace("\\", "/")
    for g in globs:
        rx = _GLOB_CACHE.get(g)
        if rx is None:
            rx = _GLOB_CACHE[g] = glob_to_regex(g)
        if rx.match(path):
            return True
    return False


def run_git(args: List[str], binary: bool = False) -> Optional[Any]:
    try:
        p = subprocess.run(
            ["git", *args], cwd=str(ROOT), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return p.stdout if binary else p.stdout.decode("utf-8", "replace")


def is_git_repo() -> bool:
    out = run_git(["rev-parse", "--is-inside-work-tree"])
    return bool(out and out.strip() == "true")


def has_head() -> bool:
    return run_git(["rev-parse", "--verify", "-q", "HEAD"]) is not None


def split_z(out: Optional[str]) -> List[str]:
    if not out:
        return []
    return [p for p in out.split("\0") if p]


def load_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}")


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=False)
        fh.write("\n")
    tmp.replace(path)


class ConfigError(Exception):
    pass


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        raise ConfigError(f"missing {CONFIG_PATH.relative_to(ROOT)}")
    cfg = load_json(CONFIG_PATH, {})
    sensors = cfg.get("sensors")
    if not isinstance(sensors, list):
        raise ConfigError("sensors.json: 'sensors' must be a list")
    EXTRA_PATH[:] = [os.path.expanduser(p) for p in cfg.get("path", [])]
    seen: Set[str] = set()
    for s in sensors:
        sid = s.get("id")
        if not sid or sid in seen:
            raise ConfigError(f"sensors.json: missing or duplicate id: {sid!r}")
        seen.add(sid)
        tier = s.get("tier", "turn")
        if tier not in TIER_RANK:
            raise ConfigError(f"sensor {sid}: unknown tier {tier!r}")
        if not (s.get("command") or s.get("on_edit") or s.get("builtin")):
            raise ConfigError(f"sensor {sid}: needs command, on_edit or builtin")
        if s.get("severity", "block") not in ("block", "warn"):
            raise ConfigError(f"sensor {sid}: severity must be block or warn")
        for key in ("rule_pattern", "show_regex", "count_regex", "metric_regex", "location_regex"):
            if s.get(key):
                try:
                    re.compile(s[key])
                except re.error as exc:
                    raise ConfigError(f"sensor {sid}: invalid {key}: {exc}")
    if not isinstance(cfg.get("rule_guidance", {}), dict):
        raise ConfigError("sensors.json: 'rule_guidance' must be an object (rule id -> text)")
    return cfg


def excludes(cfg: Dict[str, Any]) -> List[str]:
    return list(cfg.get("exclude") or DEFAULT_EXCLUDE)


# --------------------------------------------------------------------------
# Changed files and changed lines
# --------------------------------------------------------------------------

def untracked_files() -> List[str]:
    return split_z(run_git(["ls-files", "-z", "--others", "--exclude-standard"]))


def changed_files(cfg: Dict[str, Any], scope: str) -> Optional[List[str]]:
    """Repo-relative changed paths, or None when git cannot tell (not a repo)."""
    if scope == "all" or not is_git_repo():
        return None
    files: Set[str] = set()
    if scope == "staged":
        files.update(split_z(run_git(
            ["diff", "-z", "--name-only", "--no-renames", "--relative", "--cached"])))
    else:
        if has_head():
            files.update(split_z(run_git(
                ["diff", "-z", "--name-only", "--no-renames", "--relative", "HEAD"])))
        else:
            files.update(split_z(run_git(["ls-files", "-z"])))
        files.update(untracked_files())
    ex = excludes(cfg)
    return sorted(f for f in files if not matches(f, ex))


def diff_text(scope: str, paths: Optional[List[str]] = None) -> str:
    if scope == "staged":
        args = ["diff", "--relative", "-U0", "--no-color", "--no-ext-diff", "--cached"]
    elif has_head():
        args = ["diff", "--relative", "-U0", "--no-color", "--no-ext-diff", "HEAD"]
    else:
        return ""
    if paths:
        args += ["--", *paths]
    return run_git(args) or ""


def added_lines(scope: str, paths: Optional[List[str]] = None) -> List[Tuple[str, int, str]]:
    """(path, line number, text) for every line added relative to HEAD/index."""
    result: List[Tuple[str, int, str]] = []
    current: Optional[str] = None
    line_no = 0
    for raw in diff_text(scope, paths).splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip().strip('"')
            current = None if target == "/dev/null" else (
                target[2:] if target.startswith("b/") else target)
        elif raw.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)(?:,\d+)? @@", raw)
            line_no = int(m.group(1)) if m else 0
        elif raw.startswith("+") and current is not None:
            result.append((current, line_no, raw[1:]))
            line_no += 1
    if scope != "staged":
        wanted = set(paths) if paths else None
        for rel in untracked_files():
            if wanted is not None and rel not in wanted:
                continue
            for i, text in enumerate(read_text_lines(ROOT / rel), start=1):
                result.append((rel, i, text))
    return result


def read_text_lines(path: Path, limit: int = 1_000_000) -> List[str]:
    try:
        if path.stat().st_size > limit:
            return []
        data = path.read_bytes()
    except OSError:
        return []
    if b"\0" in data[:4096]:
        return []
    return data.decode("utf-8", "replace").splitlines()


def changed_line_map(scope: str, paths: List[str]) -> Dict[str, Set[int]]:
    lines: Dict[str, Set[int]] = {}
    for rel, no, _ in added_lines(scope, paths):
        lines.setdefault(rel, set()).add(no)
    return lines


def fingerprint() -> Optional[str]:
    """Identity of the current working-tree change set (harness state excluded)."""
    if not is_git_repo():
        return None
    h = hashlib.sha256()
    h.update((run_git(["rev-parse", "HEAD"]) or "no-head").encode())
    if has_head():
        diff = run_git(["diff", "--relative", "--no-color", "--no-ext-diff",
                        "--binary", "HEAD", "--", ".", STATE_PATHSPEC], binary=True)
        h.update(diff or b"")
    for rel in sorted(untracked_files()):
        if rel.startswith(".harness/state/"):
            continue
        try:
            st = (ROOT / rel).stat()
            h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode())
        except OSError:
            h.update(f"{rel}:gone\n".encode())
    return h.hexdigest()


# --------------------------------------------------------------------------
# Running sensors
# --------------------------------------------------------------------------

def sensor_cwd(s: Dict[str, Any]) -> Path:
    return (ROOT / s.get("cwd", ".")).resolve()


def rel_to(path_from_root: str, cwd: Path) -> str:
    return os.path.relpath(str(ROOT / path_from_root), str(cwd))


def expand(template: str, s: Dict[str, Any], file: Optional[str] = None,
           changed: Optional[List[str]] = None) -> str:
    cwd = sensor_cwd(s)
    values = {
        "python": shlex.quote(sys.executable or "python3"),
        "root": shlex.quote(str(ROOT)),
        "harness": shlex.quote(str(HARNESS_DIR)),
        "file": shlex.quote(rel_to(file, cwd)) if file else "",
        "changed": " ".join(shlex.quote(rel_to(f, cwd)) for f in (changed or [])),
    }
    out = template
    for key, val in values.items():
        out = out.replace("{" + key + "}", val)
    return out


def exec_command(cmd: str, cwd: Path, timeout: int) -> Tuple[Optional[int], str, float]:
    env = dict(os.environ)
    env.update({"NO_COLOR": "1", "FORCE_COLOR": "0", "TERM": "dumb",
                "HARNESS": "1"})
    if EXTRA_PATH:
        env["PATH"] = os.pathsep.join(EXTRA_PATH + [env.get("PATH", "")])
    start = time.time()
    try:
        p = subprocess.run(
            cmd, shell=True, cwd=str(cwd), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout, env=env,
        )
        out = p.stdout.decode("utf-8", "replace")
        code: Optional[int] = p.returncode
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or b""
        out = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
        out += f"\n[harness] timed out after {timeout}s"
        code = None
    except OSError as exc:
        out, code = f"[harness] could not start: {exc}", 127
    return code, ANSI_RE.sub("", out), time.time() - start


def to_repo_rel(path: str, cwd: Path) -> Optional[str]:
    p = Path(path)
    full = p if p.is_absolute() else (cwd / p)
    try:
        return os.path.relpath(str(full.resolve()), str(ROOT)).replace("\\", "/")
    except ValueError:
        return None


def filter_to_changed_lines(lines: List[str], s: Dict[str, Any], cwd: Path,
                            line_map: Dict[str, Set[int]]) -> Tuple[List[str], int, bool]:
    """Keep finding lines located on changed lines. Returns (kept, dropped, any_located)."""
    rx = re.compile(s.get("location_regex") or DEFAULT_LOCATION_RE)
    margin = int(s.get("line_margin", 1))
    kept: List[str] = []
    hints: List[str] = []
    dropped = 0
    located = False
    for line in lines:
        m = rx.search(line)
        if not m or not m.group("line"):
            if GUIDANCE_LINE_RE.match(line):
                hints.append(line)  # per-rule guidance printed by agent formatters
            continue
        located = True
        raw_path = m.group("path").replace("\\", "/")
        rel = to_repo_rel(raw_path, cwd)
        if rel not in line_map:
            # Tools print paths relative to different bases (e.g. `dart analyze lib/a.dart`
            # prints `a.dart`). Fall back to a unique suffix match among changed files.
            cands = [k for k in line_map if k == raw_path or k.endswith("/" + raw_path.lstrip("./"))]
            rel = cands[0] if len(cands) == 1 else rel
        no = int(m.group("line"))
        changed = line_map.get(rel or "", set())
        if any(abs(no - c) <= margin for c in changed):
            kept.append(line)
        else:
            dropped += 1
    if kept:
        kept.extend(hints)
    return kept, dropped, located


MSBUILD_PROJECT_SUFFIX_RE = re.compile(r"\s+\[[^\]]+\.(?:cs|fs|vb)proj(?:::[^\]]*)?\]$")


def tidy(line: str) -> str:
    """Shorter, repo-relative lines: drop the repo prefix and MSBuild's project suffix."""
    line = line.rstrip().replace(str(ROOT) + os.sep, "")
    return MSBUILD_PROJECT_SUFFIX_RE.sub("", line)


def pick_lines(output: str, s: Dict[str, Any]) -> List[str]:
    lines = [tidy(ln) for ln in output.splitlines() if ln.strip()]
    show = s.get("show_regex")
    if show:
        rx = re.compile(show, re.IGNORECASE)
        lines = [ln for ln in lines if rx.search(ln)]
    seen: Set[str] = set()
    unique = []
    for ln in lines:
        if ln not in seen:
            seen.add(ln)
            unique.append(ln)
    return unique


def extract_number(output: str, regex: Optional[str]) -> Optional[float]:
    if not regex:
        return None
    m = None
    for m in re.finditer(regex, output, re.MULTILINE):
        pass  # last match wins: summaries are usually printed last
    if not m:
        return None
    try:
        return float(m.group(1) if m.groups() else m.group(0))
    except (ValueError, IndexError):
        return None


def new_result(s: Dict[str, Any], status: str, **kw: Any) -> Dict[str, Any]:
    r = {
        "id": s["id"], "title": s.get("title", s["id"]),
        "kind": s.get("kind", ""), "tier": s.get("tier", "turn"),
        "severity": s.get("severity", "block"), "status": status,
        "summary": "", "lines": [], "more": 0, "count": None, "metric": None,
        "duration": 0.0, "log": None, "guidance": s.get("guidance", ""),
        "baseline": None,
    }
    r.update(kw)
    return r


def write_log(sid: str, cmd: str, output: str) -> str:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"{sid}.log"
    path.write_text(f"$ {cmd}\n\n{output}", encoding="utf-8")
    return os.path.relpath(str(path), str(ROOT))


def evaluate(s: Dict[str, Any], cmd: str, code: Optional[int], output: str,
             duration: float, baseline: Dict[str, Any],
             line_map: Optional[Dict[str, Set[int]]]) -> Dict[str, Any]:
    cwd = sensor_cwd(s)
    log = write_log(s["id"], cmd, output)
    max_lines = int(s.get("max_lines", 30))
    base = baseline.get(s["id"])
    lines = pick_lines(output, s)

    count: Optional[float] = None
    if s.get("count_regex"):
        crx = re.compile(s["count_regex"], re.MULTILINE)
        count = float(len(crx.findall(output)))
    metric = extract_number(output, s.get("metric_regex"))
    r = new_result(s, "pass", duration=round(duration, 2), log=log,
                   count=count, metric=metric, baseline=base)

    if code is None:
        r.update(status="error", summary=f"could not check: timed out after {s.get('timeout', 300)}s",
                 lines=lines[-max_lines:])
        return r
    if code in (126, 127) or code in s.get("error_exit_codes", []):
        r.update(status="error", summary=f"could not check: exit {code}",
                 lines=lines[-max_lines:])
        return r

    ok_codes = s.get("ok_exit_codes", [0])
    # warn_exit_codes: the tool reports something the agent must see but that must not block
    # (e.g. sonar.py exit 2 = changed lines without test coverage).
    warn_only = code in s.get("warn_exit_codes", [])
    failed = code not in ok_codes
    note = ""

    if s.get("line_filter") == "changed" and line_map is not None and lines:
        kept, dropped, located = filter_to_changed_lines(lines, s, cwd, line_map)
        if located:
            lines = kept
            if dropped:
                note = f"{dropped} pre-existing finding(s) outside changed lines hidden"
            if failed and not kept:
                failed = False
                note = note or "findings exist only outside changed lines"

    if s.get("ratchet"):
        value = metric if metric is not None else count
        if value is None:
            r.update(status="error", summary="could not check: ratchet value not found in output",
                     lines=lines[-max_lines:])
            return r
        if base is None:
            note = (note + "; " if note else "") + "no baseline recorded (run: sensors.py baseline)"
        else:
            higher_better = bool(s.get("higher_is_better", False))
            ref = base.get("value")
            tol = float(s.get("tolerance", 0))
            worse = (value < ref - tol) if higher_better else (value > ref + tol)
            failed = worse
            trend = "worse than" if worse else ("same as" if value == ref else "better than")
            note = (note + "; " if note else "") + f"{value:g} vs baseline {ref:g} ({trend} baseline)"

    target = s.get("target")
    if target is not None and metric is not None:
        higher_better = bool(s.get("higher_is_better", False))
        below = metric < target if higher_better else metric > target
        if below:
            failed = True
            note = (note + "; " if note else "") + f"{s.get('metric_name', 'metric')} {metric:g} misses target {target:g}"

    if failed and not lines:
        # The filter matched nothing: show the raw tail rather than an empty report.
        lines = [tidy(ln) for ln in output.splitlines() if ln.strip()][-max_lines:]
    if failed:
        shown = lines[:max_lines] if s.get("show_regex") or s.get("line_filter") else lines[-max_lines:]
        blocks = s.get("severity", "block") == "block" and not (warn_only and not s.get("ratchet"))
        r.update(status="fail" if blocks else "warn",
                 summary=note or f"exit {code}", lines=shown,
                 more=max(0, len(lines) - len(shown)))
    else:
        r.update(status="pass", summary=note)
    return r


def builtin_suppressions(s: Dict[str, Any], scope: str,
                         changed: Optional[List[str]]) -> Dict[str, Any]:
    if changed is None:
        return new_result(s, "skipped", summary="needs git to see added lines")
    # The harness's own files mention suppression markers in messages; changes to them are
    # reported by the protected-config sensor instead.
    targets = [f for f in changed if Path(f).suffix in SUPPRESSION_FILE_EXT
               and not f.startswith(".harness/")]
    if s.get("paths"):
        targets = [f for f in targets if matches(f, s["paths"])]
    if not targets:
        return new_result(s, "pass", summary="no relevant changed files")
    compiled = [(kind, re.compile(rx)) for kind, rx in SUPPRESSION_PATTERNS]
    hits: List[str] = []
    blocking = 0
    for rel, no, text in added_lines(scope, targets):
        for kind, rx in compiled:
            if rx.search(text):
                justified = bool(JUSTIFICATION_RE.search(text))
                bad = kind == "focus" or not justified
                blocking += 1 if bad else 0
                tag = {"focus": "focused test", "skip": "skipped test",
                       "suppress": "suppression"}[kind]
                why = "" if not bad else (" (remove it)" if kind == "focus" else " (no justification)")
                hits.append(f"{rel}:{no}: added {tag}{why}: {text.strip()[:160]}")
                break
    if not hits:
        return new_result(s, "pass", count=0.0)
    status = "pass"
    if blocking:
        status = "fail" if s.get("severity", "block") == "block" else "warn"
    elif hits:
        status = "warn"
    return new_result(
        s, status, count=float(len(hits)), lines=hits[:30], more=max(0, len(hits) - 30),
        summary=f"{len(hits)} added suppression/skip marker(s), {blocking} without justification",
        guidance=s.get("guidance") or (
            "Fix the underlying finding instead of silencing it. If silencing is really right, "
            "keep it and add the reason on the same line (e.g. `-- reason`). Never commit focused tests."),
    )


def builtin_protected(s: Dict[str, Any], cfg: Dict[str, Any],
                      changed: Optional[List[str]]) -> Dict[str, Any]:
    if changed is None:
        return new_result(s, "skipped", summary="needs git to see changed files")
    globs = list(cfg.get("protected", [])) + [".harness/sensors.json", ".harness/baseline.json"]
    hit = [f for f in changed if matches(f, globs)]
    if not hit:
        return new_result(s, "pass")
    status = "warn" if s.get("severity", "warn") == "warn" else "fail"
    return new_result(
        s, status, count=float(len(hit)), lines=hit,
        summary="harness/quality configuration changed",
        guidance=s.get("guidance") or (
            "These files decide what the sensors check. If the user did not ask for this change, "
            "revert it. If they did, say so explicitly in your final answer."),
    )


IMPORT_RE = {
    "dart": re.compile(r"^\s*(?:import|export|part)\s+['\"]([^'\"]+)['\"]", re.MULTILINE),
    "ts": re.compile(
        r"(?:^\s*(?:import|export)\b[^'\"]*?\bfrom\s*|^\s*import\s*|\brequire\s*\(\s*|\bimport\s*\(\s*)['\"]([^'\"]+)['\"]",
        re.MULTILINE),
}
IMPORT_RE["python"] = re.compile(r"^\s*(?:from\s+(\.*[\w.]*)\s+import|import\s+([\w.]+))", re.MULTILINE)
IMPORT_EXT = {"dart": (".dart",), "ts": (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"),
              "python": (".py",)}


def resolve_import(spec: str, file_rel: str, s: Dict[str, Any]) -> Optional[str]:
    """Repo-relative target of an import, or 'pkg:<name>' for external packages."""
    lang = s.get("language", "ts")
    if lang == "python":
        return resolve_python(spec, file_rel, s)
    if lang == "generic":
        for prefix, target in (s.get("module_map") or {}).items():
            if spec.startswith(prefix):
                rest = spec[len(prefix):].replace(".", "/")
                return os.path.normpath(target.rstrip("/") + "/" + rest).replace("\\", "/")
        if not spec.startswith((".", "/")):
            return "pkg:" + re.split(r"[./:]", spec)[0]
        return os.path.normpath(os.path.join(os.path.dirname(file_rel), spec)).replace("\\", "/")
    if lang == "dart":
        if spec.startswith("dart:"):
            return None
        if spec.startswith("package:"):
            name, _, rest = spec[len("package:"):].partition("/")
            if name == s.get("package"):
                return os.path.normpath(os.path.join(s.get("root", "."), "lib", rest)).replace("\\", "/")
            return f"pkg:{name}"
    else:
        for alias, target in (s.get("aliases") or {}).items():
            if spec.startswith(alias):
                return os.path.normpath(target + spec[len(alias):]).replace("\\", "/")
        if not spec.startswith("."):
            parts = spec.split("/")
            return "pkg:" + ("/".join(parts[:2]) if spec.startswith("@") else parts[0])
    return os.path.normpath(os.path.join(os.path.dirname(file_rel), spec)).replace("\\", "/")


def resolve_python(spec: str, file_rel: str, s: Dict[str, Any]) -> Optional[str]:
    if spec.startswith("."):
        dots = len(spec) - len(spec.lstrip("."))
        base = os.path.dirname(file_rel)
        for _ in range(dots - 1):
            base = os.path.dirname(base)
        rest = spec.lstrip(".").replace(".", "/")
        target = os.path.join(base, rest) if rest else base
        return py_module_path(target)
    rel = spec.replace(".", "/")
    for root in s.get("module_roots") or [s.get("root", ".")]:
        cand = os.path.normpath(os.path.join(root, rel))
        if (ROOT / (cand + ".py")).exists() or (ROOT / cand).is_dir():
            return py_module_path(cand)
    return "pkg:" + spec.split(".")[0]


def py_module_path(target: str) -> str:
    target = os.path.normpath(target).replace("\\", "/")
    if (ROOT / target).is_dir():
        return target + "/__init__.py"
    return target + ".py"


def builtin_imports(s: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Architecture sensor: forbidden imports between layers/modules (Dart, TS/JS)."""
    lang = s.get("language", "ts")
    if lang == "generic":
        if not s.get("import_regex") or not s.get("extensions"):
            return new_result(s, "error", summary="could not check: generic needs import_regex and extensions")
        rx = re.compile(s["import_regex"], re.MULTILINE)
    else:
        rx = IMPORT_RE.get(lang)
    if rx is None:
        return new_result(s, "error", summary=f"could not check: unsupported language {lang!r}")
    rules = s.get("rules") or []
    if not rules:
        return new_result(s, "error", summary="could not check: no rules configured")
    exts = tuple(s.get("extensions") or IMPORT_EXT.get(lang, ()))
    ex = excludes(cfg)
    base = ROOT / s.get("root", ".")
    violations: List[str] = []
    hints: Dict[str, str] = {}
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, ROOT).replace("\\", "/")
        dirnames[:] = [d for d in dirnames
                       if not matches(f"{rel_dir}/{d}/x" if rel_dir != "." else f"{d}/x", ex)]
        for fn in filenames:
            if not fn.endswith(exts):
                continue
            rel = f"{rel_dir}/{fn}" if rel_dir != "." else fn
            applicable = [r for r in rules if matches(rel, [r["from"]] if isinstance(r["from"], str) else r["from"])]
            if not applicable or matches(rel, ex):
                continue
            scanned += 1
            text = "\n".join(read_text_lines(ROOT / rel))
            for m in rx.finditer(text):
                spec = next((g for g in m.groups() if g), None) if m.groups() else m.group(0)
                if not spec:
                    continue
                target = resolve_import(spec, rel, s)
                if not target:
                    continue
                for r in applicable:
                    forbidden = r.get("forbid", [])
                    if isinstance(forbidden, str):
                        forbidden = [forbidden]
                    allowed = r.get("allow", [])
                    if matches(target, forbidden) and not matches(target, allowed):
                        line = text.count("\n", 0, m.start()) + 1
                        name = r.get("name", r["from"])
                        violations.append(f"{rel}:{line}: [{name}] imports {spec}")
                        if r.get("message"):
                            hints[name] = r["message"]
                        break
    if scanned == 0:
        return new_result(s, "error", summary="could not check: no files matched any rule's 'from' glob")
    if not violations:
        return new_result(s, "pass", summary=f"{scanned} files checked", count=0.0)
    lines = violations[:40] + [f"  → [{k}] {v}" for k, v in hints.items()]
    status = "fail" if s.get("severity", "block") == "block" else "warn"
    return new_result(s, status, count=float(len(violations)), lines=lines,
                      more=max(0, len(violations) - 40),
                      summary=f"{len(violations)} forbidden import(s) in {scanned} files")


def select_sensors(cfg: Dict[str, Any], tier: Optional[str], only: Optional[str],
                   ids: Optional[List[str]]) -> List[Dict[str, Any]]:
    chosen = []
    for s in cfg["sensors"]:
        if s.get("enabled", True) is False:
            continue
        if not (s.get("command") or s.get("builtin")):
            continue  # edit-only sensor
        if ids:
            if s["id"] in ids:
                chosen.append(s)
            continue
        rank = TIER_RANK[s.get("tier", "turn")]
        if only:
            if s.get("tier", "turn") == only:
                chosen.append(s)
        elif rank <= TIER_RANK[tier or "turn"]:
            chosen.append(s)
    return chosen


def run_sensors(cfg: Dict[str, Any], sensors: List[Dict[str, Any]], scope: str,
                trigger: str) -> List[Dict[str, Any]]:
    changed = changed_files(cfg, scope)
    baseline = load_json(BASELINE_PATH, {})
    results = []
    line_map_cache: Dict[str, Dict[str, Set[int]]] = {}
    status_by_id: Dict[str, str] = {}
    for s in sensors:
        broken = [d for d in s.get("requires", []) if status_by_id.get(d) in ("fail", "error")]
        if broken:
            r = new_result(s, "skipped", summary=f"needs {', '.join(broken)} to pass first")
        elif s.get("builtin") == "suppressions":
            r = builtin_suppressions(s, scope, changed)
        elif s.get("builtin") == "protected":
            r = builtin_protected(s, cfg, changed)
        elif s.get("builtin") == "imports":
            if changed is not None and s.get("paths") and not any(matches(f, s["paths"]) for f in changed):
                r = new_result(s, "skipped", summary="no relevant changes")
            else:
                start = time.time()
                r = builtin_imports(s, cfg)
                r["duration"] = round(time.time() - start, 2)
        elif s.get("builtin"):
            r = new_result(s, "error", summary=f"unknown builtin {s['builtin']!r}")
        else:
            relevant = changed
            if changed is not None and s.get("paths"):
                relevant = [f for f in changed if matches(f, s["paths"])]
            if changed is not None and s.get("paths") and not relevant:
                r = new_result(s, "skipped", summary="no relevant changes")
            else:
                use_changed_cmd = changed is not None and s.get("changed_command")
                existing = [f for f in (relevant or []) if (ROOT / f).exists()]
                if use_changed_cmd and not existing:
                    r = new_result(s, "skipped", summary="relevant changes are deletions only")
                else:
                    template = s["changed_command"] if use_changed_cmd else s["command"]
                    cmd = expand(template, s, changed=existing)
                    line_map = None
                    if s.get("line_filter") == "changed" and changed is not None:
                        key = s["id"]
                        line_map = line_map_cache.setdefault(
                            key, changed_line_map(scope, relevant or []))
                    code, out, dur = exec_command(cmd, sensor_cwd(s), int(s.get("timeout", 300)))
                    r = evaluate(s, cmd, code, out, dur, baseline, line_map)
        status_by_id[s["id"]] = r["status"]
        results.append(r)
        log_history(r, trigger, scope)
    return results


def run_edit(cfg: Dict[str, Any], rel: str) -> List[Dict[str, Any]]:
    """Per-file sensors for one edited file."""
    rel = rel.replace("\\", "/")
    if matches(rel, excludes(cfg)) or not (ROOT / rel).exists():
        return []
    results = []
    line_map: Optional[Dict[str, Set[int]]] = None
    for s in cfg["sensors"]:
        if s.get("enabled", True) is False or not s.get("on_edit"):
            continue
        if s.get("paths") and not matches(rel, s["paths"]):
            continue
        cwd = sensor_cwd(s)
        if rel_to(rel, cwd).startswith(".."):
            continue
        if s.get("fix_on_edit"):
            exec_command(expand(s["fix_on_edit"], s, file=rel), cwd, int(s.get("edit_timeout", 30)))
        cmd = expand(s["on_edit"], s, file=rel)
        code, out, dur = exec_command(cmd, cwd, int(s.get("edit_timeout", 30)))
        if s.get("line_filter") == "changed" and line_map is None and is_git_repo():
            line_map = changed_line_map("changed", [rel])
        es = dict(s)
        es.pop("ratchet", None)
        es.pop("target", None)
        r = evaluate(es, cmd, code, out, dur, {}, line_map if s.get("line_filter") == "changed" else None)
        results.append(r)
        log_history(r, "edit", "file")
    return results


def log_history(r: Dict[str, Any], trigger: str, scope: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with HISTORY_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "ts": now_iso(), "sensor": r["id"], "status": r["status"],
                "trigger": trigger, "scope": scope, "count": r["count"],
                "metric": r["metric"], "duration": r["duration"],
            }) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

ICON = {"pass": "✓", "fail": "✗", "warn": "!", "error": "?", "skipped": "-"}


def format_agent(results: List[Dict[str, Any]], header: str, cfg: Dict[str, Any],
                 quiet_pass: bool = False) -> str:
    by = {k: [r for r in results if r["status"] == k] for k in ICON}
    total = sum(r["duration"] for r in results)
    out = [f"HARNESS SENSORS ({header}) — {len(by['fail'])} failed, {len(by['error'])} could not check, "
           f"{len(by['warn'])} warnings, {len(by['pass'])} passed, {len(by['skipped'])} skipped "
           f"[{total:.1f}s]"]
    for status in ("fail", "error", "warn"):
        for r in by[status]:
            label = {"fail": "FAILED", "error": "COULD NOT CHECK", "warn": "WARNING"}[status]
            out.append(f"{ICON[status]} {r['id']} — {r['title']}: {label}"
                       + (f" — {r['summary']}" if r["summary"] else ""))
            for ln in r["lines"]:
                out.append(f"    {ln[:300]}")
            if r["more"]:
                out.append(f"    … {r['more']} more line(s); full output: {r['log']}")
            elif r["log"] and status != "warn":
                out.append(f"    full output: {r['log']}")
            if r["guidance"]:
                out.append(f"    → {r['guidance']}")
    if not quiet_pass:
        if by["pass"]:
            out.append("✓ passed: " + ", ".join(
                r["id"] + (f" ({r['summary']})" if r["summary"] else "") for r in by["pass"]))
        if by["skipped"]:
            out.append("- skipped: " + ", ".join(f"{r['id']} ({r['summary']})" for r in by["skipped"]))
    hits = matching_rule_guidance(by["fail"] + by["warn"], cfg)
    if hits:
        out.append("RULE GUIDANCE — what this project wants done about the rules that fired:")
        for rule, text in hits:
            out.append(f"  - {rule}: {text}")
    if (by["fail"] or by["error"]) and cfg.get("guidance"):
        out.append(f"GUIDANCE: {cfg['guidance']}")
    return "\n".join(out)


def rule_ids(lines: Iterable[str], pattern: Optional[str]) -> List[str]:
    if not pattern:
        return []
    rx = re.compile(pattern)
    found = []
    for ln in lines:
        m = rx.search(ln)
        if m:
            found.append(m.group(1) if m.groups() else m.group(0))
    return found


def matching_rule_guidance(results: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Entries of cfg["rule_guidance"] whose rule id appears in the shown findings.

    A tool's stock message says which rule broke, not what this project wants done about it
    (fix, suppress with a reason, raise a per-file threshold). Matching here instead of in a
    per-tool formatter makes it work for every linter/analyzer. With a sensor `rule_pattern`
    the ids are extracted exactly; otherwise a guidance key matches as a whole token.
    """
    table = cfg.get("rule_guidance") or {}
    if not table:
        return []
    sensors = {s["id"]: s for s in cfg.get("sensors", [])}
    hits: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    for r in results:
        lines = r.get("lines") or []
        ids = set(rule_ids(lines, sensors.get(r["id"], {}).get("rule_pattern")))
        text = "\n".join(lines)
        for rule, guidance in table.items():
            if rule in seen:
                continue
            if rule in ids or rule == r["id"] or re.search(
                    r"(?<![\w/@-])" + re.escape(rule) + r"(?![\w/-])", text, re.IGNORECASE):
                seen.add(rule)
                hits.append((rule, guidance))
    return hits[:12]


def blocking(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in results if r["status"] in ("fail", "error") and r["severity"] == "block"]


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config()
    sensors = select_sensors(cfg, args.tier, args.only, args.sensor)
    if not sensors:
        print("HARNESS SENSORS: no sensors selected")
        return 0
    scope = args.scope or ("staged" if (args.only or args.tier) == "commit" else "changed")
    fp_before = fingerprint() if scope == "changed" else None
    results = run_sensors(cfg, sensors, scope, trigger=args.trigger)
    if args.format == "json":
        print(json.dumps(results, indent=2))
    else:
        header = (f"sensor {', '.join(args.sensor)}" if args.sensor
                  else f"tier {args.only or args.tier}") + f", scope {scope}"
        print(format_agent(results, header, cfg, args.quiet_pass))
    failing = blocking(results)
    covers_turn = args.only in (None, "turn") and not args.sensor
    if not failing and scope == "changed" and covers_turn and fp_before and fp_before == fingerprint():
        save_json(GREEN_PATH, {"fingerprint": fp_before, "at": now_iso()})
    return 1 if failing else 0


def cmd_edit(args: argparse.Namespace) -> int:
    cfg = load_config()
    rel = os.path.relpath(str(Path(args.file).resolve()), str(ROOT))
    if rel.startswith(".."):
        return 0
    results = run_edit(cfg, rel)
    bad = [r for r in results if r["status"] in ("fail", "error", "warn")]
    if bad:
        print(format_agent(bad, f"after edit of {rel}", cfg, quiet_pass=True))
    return 1 if blocking(results) else 0


def cmd_baseline(args: argparse.Namespace) -> int:
    cfg = load_config()
    targets = [s for s in cfg["sensors"]
               if s.get("ratchet") and s.get("command") and (not args.sensor or s["id"] in args.sensor)]
    if not targets:
        print("No ratchet sensors configured.")
        return 0
    baseline = load_json(BASELINE_PATH, {})
    head = (run_git(["rev-parse", "--short", "HEAD"]) or "").strip() or None
    status = 0
    for s in targets:
        cmd = expand(s["command"], s)
        code, out, _ = exec_command(cmd, sensor_cwd(s), int(s.get("timeout", 300)))
        metric = extract_number(out, s.get("metric_regex"))
        count = float(len(re.findall(s["count_regex"], out, re.MULTILINE))) if s.get("count_regex") else None
        value = metric if metric is not None else count
        if code is None or code in (126, 127) or value is None:
            print(f"? {s['id']}: could not record baseline (exit {code}); see {write_log(s['id'], cmd, out)}")
            status = 1
            continue
        baseline[s["id"]] = {"value": value, "recorded": now_iso(), "commit": head}
        print(f"✓ {s['id']}: baseline {value:g}")
    save_json(BASELINE_PATH, baseline)
    return status


def cmd_list(_: argparse.Namespace) -> int:
    cfg = load_config()
    for s in cfg["sensors"]:
        flags = []
        if s.get("on_edit"):
            flags.append("on-edit")
        if s.get("ratchet"):
            flags.append("ratchet")
        if s.get("line_filter"):
            flags.append("changed-lines")
        if s.get("enabled", True) is False:
            flags.append("DISABLED")
        print(f"{s['id']:<24} tier={s.get('tier', 'turn'):<6} kind={s.get('kind', '-'):<16} "
              f"sev={s.get('severity', 'block'):<5} {' '.join(flags)}")
    return 0


def cmd_changed(args: argparse.Namespace) -> int:
    cfg = load_config()
    files = changed_files(cfg, args.scope)
    if files is None:
        print("(not a git repository: every sensor treats all files as relevant)")
    else:
        print("\n".join(files) if files else "(no changes)")
    return 0


# Commands that resolve at run time through a package manager or SDK; `doctor` checks only
# that the wrapper itself exists, not the tool behind it.
WRAPPERS = {"npx", "pnpm", "yarn", "bunx", "bun", "npm", "uv", "uvx", "poetry", "pipenv",
            "dotnet", "flutter", "dart", "go", "cargo", "mvn", "gradle", "bundle", "composer",
            "mix", "swift", "sbt", "pre-commit"}
SHELL_WORDS = {"true", "false", "test", "[", "echo", "cd", "exit", "if", "for", "set", "env",
               "export", "sh", "bash"}


def command_head(cmd: str) -> Optional[str]:
    """First real program of a shell command (skips VAR=value prefixes)."""
    for part in re.split(r"&&|\|\||;|\|", cmd):
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            words = words[1:]
        if words and words[0] not in ("cd",):
            return words[0]
    return None


def resolves(prog: str, cwd: Path) -> Tuple[bool, str]:
    if prog in SHELL_WORDS:
        return True, "shell builtin"
    if "/" in prog or prog.startswith("."):
        path = Path(os.path.expanduser(prog))
        path = path if path.is_absolute() else cwd / path
        return (path.exists(), str(path))
    search = os.pathsep.join(EXTRA_PATH + [os.environ.get("PATH", "")])
    found = shutil.which(prog, path=search)
    if found and Path(prog).name in WRAPPERS:
        return True, f"{found} (wrapper: the tool behind it resolves at run time — run the sensor once)"
    return (bool(found), found or "not on PATH")


def cmd_doctor(_: argparse.Namespace) -> int:
    """Catch the quiet failure: a sensor whose command does not exist fails every run, the
    agent learns the report is noise, and the person believes they have a check they do not."""
    cfg = load_config()
    bad = 0
    for s in cfg["sensors"]:
        if s.get("enabled", True) is False or s.get("builtin"):
            continue
        cwd = sensor_cwd(s)
        if not cwd.is_dir():
            print(f"✗ {s['id']}: cwd {cwd} does not exist")
            bad += 1
            continue
        for key in ("command", "changed_command", "on_edit", "fix_on_edit"):
            if not s.get(key):
                continue
            prog = command_head(expand(s[key], s, file="x", changed=["x"]))
            if prog is None:
                continue
            prog = prog.strip("'\"")
            ok, where = resolves(prog, cwd)
            print(f"{'✓' if ok else '✗'} {s['id']}.{key}: {prog} → {where}")
            bad += 0 if ok else 1
        if s.get("tier", "turn") == "turn" and s.get("timeout") and int(s["timeout"]) > 180:
            print(f"! {s['id']}: turn-tier timeout {s['timeout']}s — slow for the Stop hook")
    print(f"{bad} unresolved command(s)" if bad else "all sensor commands resolve")
    return 1 if bad else 0


def cmd_rules(args: argparse.Namespace) -> int:
    """Run one sensor on the whole tree and count its findings by rule id — the number to show
    the user before choosing severities and baselines."""
    cfg = load_config()
    s = next((x for x in cfg["sensors"] if x["id"] == args.sensor), None)
    if s is None or not s.get("command"):
        print(f"no sensor {args.sensor!r} with a command")
        return 2
    cmd = expand(s["command"], s)
    code, out, dur = exec_command(cmd, sensor_cwd(s), int(s.get("timeout", 300)))
    log = write_log(s["id"], cmd, out)
    pattern = s.get("rule_pattern")
    counts: Dict[str, int] = {}
    if pattern:
        for rid in rule_ids(out.splitlines(), pattern):
            counts[rid] = counts.get(rid, 0) + 1
    else:
        low = out.lower()
        for rid in (cfg.get("rule_guidance") or {}):
            n = low.count(rid.lower())
            if n:
                counts[rid] = n
    if args.json:
        print(json.dumps({"sensor": s["id"], "exit": code, "seconds": round(dur, 1),
                          "pattern": bool(pattern), "rules": counts, "log": log}, indent=2))
        return 0
    print(f"{s['id']}: exit {code}, {dur:.1f}s, full output {log}")
    if not pattern:
        print("(no rule_pattern: counted only the rule ids listed in rule_guidance)")
    if not counts:
        print("no findings matched" + ("; if the command failed, the rule_pattern does not "
                                        "match this tool's output — fix it before counting"
                                        if code not in (0, None) else ""))
    for rid, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"{n:>6}  {rid}")
    print(f"{sum(counts.values()):>6}  total")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = load_config()
    cutoff = _dt.datetime.now().astimezone() - _dt.timedelta(days=args.days)
    stats: Dict[str, Dict[str, Any]] = {}
    try:
        lines = HISTORY_PATH.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for ln in lines:
        try:
            e = json.loads(ln)
            ts = _dt.datetime.fromisoformat(e["ts"])
        except (ValueError, KeyError):
            continue
        if ts < cutoff:
            continue
        st = stats.setdefault(e["sensor"], {"runs": 0, "fail": 0, "error": 0, "warn": 0,
                                            "skipped": 0, "dur": 0.0, "last_fail": None})
        st["runs"] += 1
        st["dur"] += float(e.get("duration") or 0)
        if e["status"] in ("fail", "error", "warn", "skipped"):
            st[e["status"]] += 1
        if e["status"] == "fail":
            st["last_fail"] = e["ts"]
    print(f"Sensor effectiveness, last {args.days} days ({HISTORY_PATH.relative_to(ROOT)})")
    print(f"{'sensor':<24}{'runs':>6}{'fail':>6}{'err':>5}{'warn':>6}{'skip':>6}{'avg s':>8}  notes")
    configured = {s["id"]: s for s in cfg["sensors"]}
    for sid in list(configured) + [k for k in stats if k not in configured]:
        st = stats.get(sid)
        if not st:
            print(f"{sid:<24}{0:>6}{'':>6}{'':>5}{'':>6}{'':>6}{'':>8}  never ran — check wiring")
            continue
        executed = st["runs"] - st["skipped"]
        avg = st["dur"] / executed if executed else 0.0
        notes = []
        if executed >= 10 and st["fail"] == 0 and st["warn"] == 0:
            notes.append("never fired: stable area or weak detection — test it with a deliberate violation")
        if executed >= 5 and st["fail"] / executed > 0.5:
            notes.append("fails most runs: noisy or too strict — tune rules or baseline")
        if st["error"]:
            notes.append(f"{st['error']} run(s) could not check")
        tier = configured.get(sid, {}).get("tier")
        if tier == "turn" and avg > 60:
            notes.append("slow for turn tier — consider commit tier")
        if sid not in configured:
            notes.append("no longer configured")
        print(f"{sid:<24}{st['runs']:>6}{st['fail']:>6}{st['error']:>5}{st['warn']:>6}"
              f"{st['skipped']:>6}{avg:>8.1f}  {'; '.join(notes)}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Harness sensor runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--tier", choices=list(TIER_RANK), default="turn")
    p.add_argument("--only", choices=list(TIER_RANK))
    p.add_argument("--sensor", action="append")
    p.add_argument("--scope", choices=["changed", "staged", "all"])
    p.add_argument("--format", choices=["agent", "json"], default="agent")
    p.add_argument("--quiet-pass", action="store_true")
    p.add_argument("--trigger", default="manual")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("edit")
    p.add_argument("file")
    p.set_defaults(fn=cmd_edit)
    p = sub.add_parser("baseline")
    p.add_argument("--sensor", action="append")
    p.set_defaults(fn=cmd_baseline)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    p = sub.add_parser("rules")
    p.add_argument("sensor")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_rules)
    p = sub.add_parser("changed")
    p.add_argument("--scope", choices=["changed", "staged"], default="changed")
    p.set_defaults(fn=cmd_changed)
    p = sub.add_parser("report")
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except ConfigError as exc:
        print(f"HARNESS CONFIG ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
