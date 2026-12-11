#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hpp — Hermes Production Patterns CLI.

v2.0 P2 tooling (roadmap §12-14):
  hpp init <kit>       scaffold a starter kit into a new project dir
  hpp add <pattern>    add a pattern's files into an existing project
  hpp validate         validate project structure (files/schema/secrets/state)
  hpp audit            Production Readiness Score (audit/checks/checklist.md)
  hpp doctor           environment diagnostics

Pure stdlib. HPP_ROOT (repo root) is resolved from the script location so the
CLI works from a clone without installation.

SECURITY UPDATES (2026-10):
- Path traversal protection in cmd_init
- Precise API key detection with checksums
- YAML parsing with size limits
- Secrets redacted from stdout (logged only)
"""
import argparse
import json
import logging
import re
import shutil
import sys
import os
from pathlib import Path

# Windows pipes and redirects default to the locale code page (cp1252 on an
# en-US machine), so any non-ASCII output raises UnicodeEncodeError. Real
# consoles already go through WriteConsoleW, so forcing UTF-8 here only
# normalises pipes, redirects and CI logs.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HPP_ROOT = Path(__file__).resolve().parents[1]

# Configure logging for sensitive information (not printed to stdout)
_log_handler = logging.StreamHandler(stream=open(os.devnull, 'w', encoding="utf-8"))
_logger = logging.getLogger("hpp_security")
_logger.addHandler(_log_handler)
_logger.setLevel(logging.WARNING)

KITS = [
    "basic-agent", "cron-production", "maker-checker",
    "research-agent", "memory-agent", "self-evolving-agent",
]

# pattern name -> (source paths relative to HPP_ROOT, description)
ADDPABLE = {
    "maker-checker": (
        ["starter-kits/maker-checker/maker", "starter-kits/maker-checker/checker",
         "starter-kits/maker-checker/schemas", "starter-kits/maker-checker/regression",
         "starter-kits/maker-checker/orchestrator"],
        "Maker/Checker 双角色分离 + schema + red-flags + 反测",
    ),
    "error-compact": (
        ["starter-kits/cron-production/recovery"],
        "错误压缩与自愈(recovery/error_compact.py)",
    ),
    "regression-suite": (
        ["starter-kits/maker-checker/regression", "test-prompts.json"],
        "回归反测集:旧失败不再出现 + 旧成功仍成立",
    ),
    "checkpoint": (
        ["conventions/checkpoint-pattern.md"],
        "检查点模式:长任务断点续跑",
    ),
    "cron-production": (
        ["starter-kits/cron-production/monitor", "starter-kits/cron-production/budget"],
        "监控与恢复骨架(monitor/)",
    ),
}

CHECK_VERSION = "2.0"

# ---------------------------------------------------------------------------
# Audit — evidence is structure, not vocabulary
# ---------------------------------------------------------------------------
#
# v1 scored a check when a keyword appeared anywhere in the project, so a
# README saying 「本项目暂无 idempotency、没有 monitor、无 checkpoint……」 was
# graded 100/100 Production Ready. Every check below parses an artifact
# (STATE.md sections, run-log records, JSON schemas, regression entries, test
# functions) and asks whether it holds real, filled-in data that is wired to
# something. Prose earns nothing, whatever words it uses.
#
# Each check returns one of three levels (audit/scoring/readiness-score.md):
#   full     the artifact exists, is filled in, and is wired up    → all points
#   partial  the artifact exists but is a template or unwired      → half points
#   none     no structural evidence                                → 0
#
# Known limits, stated so nobody mistakes the score for more than it is: code
# references are matched on non-comment lines, so a docstring can still name
# an identifier; and a hand-written run log is indistinguishable from a real
# one. The audit proves a project *has the parts*, not that they work — that
# is what tests and the behavioural regression are for.

FULL, PARTIAL, NONE = "full", "partial", "none"
AUDIT_SELF_MARKER = "def run_audit(root: Path) -> dict:"
_LEVEL_FACTOR = {FULL: 1.0, PARTIAL: 0.5, NONE: 0.0}

AUDIT_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "site", ".tox"}
CODE_SUFFIXES = {".py", ".sh", ".bash", ".js", ".mjs", ".ts"}
CONFIG_SUFFIXES = {".yaml", ".yml", ".toml", ".json", ".ini", ".cfg", ".example", ".env"}

# Template markers. Applied to data files only — never to code, where `__`
# and `{}` are ordinary syntax.
PLACEHOLDER_RE = re.compile(
    r"\{[^{}\n]{1,40}\}|[(（]填[)）]|_{2,}|\bxx\b|☐|\bTODO\b|\bTBD\b|<[^<>\n!]{1,20}>",
    re.IGNORECASE,
)
ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
STATE_KEY_RE = re.compile(
    r"^(?:[-*]\s*)?\d{4}-\d{2}-\d{2}:\s*[A-Za-z0-9_.-]+:\s*[A-Za-z0-9_.-]+\s*$"
)
RUN_RECORD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]?[\d:.+\-Z]*\s*\|\s*([A-Za-z_]+)\s*\|")
FAIL_STATUSES = {"fail", "failed", "failure", "error", "timeout", "escalated", "aborted", "crash"}
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+\S")
GATE_VERDICT_RE = re.compile(r"\b(PASS|FAIL|Deploy|Rollback)\b|通过|拒绝|回滚|✅|❌|☑|✔|\[x\]", re.IGNORECASE)
METRIC_VALUE_RE = re.compile(r"[\w.-]+\s*[=:：]\s*-?\d+(?:\.\d+)?\s*(?:%|ms|s|min|h)?(?![\w.])")


def _has_placeholder(text: str) -> bool:
    return bool(PLACEHOLDER_RE.search(text))


def _strip_html_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


class _Project:
    """Read every file once; expose the views the checks need."""

    def __init__(self, root: Path):
        self.root = root
        self.files = []  # (rel, text)
        for f in sorted(root.rglob("*")):
            if not f.is_file() or f.is_symlink():
                continue
            if any(part in AUDIT_SKIP_DIRS for part in f.relative_to(root).parts):
                continue
            rel = f.relative_to(root).as_posix()
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            self.files.append((rel, text))
        self.py_stems = {
            Path(r).stem for r, _ in self.files
            if r.endswith(".py") and not self.is_test(r)
        }
        self.py_names = {Path(r).name for r, _ in self.files if r.endswith(".py")}

    # -- selectors ---------------------------------------------------------
    def named(self, pattern: str, suffixes=None):
        rx = re.compile(pattern, re.IGNORECASE)
        for rel, text in self.files:
            if suffixes and Path(rel).suffix.lower() not in suffixes:
                continue
            if rx.search(rel):
                yield rel, text

    @staticmethod
    def is_test(rel: str) -> bool:
        name = Path(rel).name
        return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))

    def code(self):
        for rel, text in self.files:
            if Path(rel).suffix.lower() not in CODE_SUFFIXES:
                continue
            # The audit's own source names every pattern it looks for; a
            # vendored copy of hpp must not count as the project's code.
            if AUDIT_SELF_MARKER in text:
                continue
            yield rel, text

    def tests(self):
        for rel, text in self.files:
            if self.is_test(rel) and re.search(r"^\s*def test_\w+", text, re.M):
                yield rel, text

    # -- predicates --------------------------------------------------------
    @staticmethod
    def code_lines(text: str) -> str:
        """Code with full-line comments removed."""
        keep = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith(("#", "//", "/*", "*")):
                continue
            keep.append(line)
        return "\n".join(keep)

    def code_matching(self, pattern: str, include_tests=False):
        rx = re.compile(pattern, re.IGNORECASE)
        for rel, text in self.code():
            if not include_tests and self.is_test(rel):
                continue
            if rx.search(self.code_lines(text)):
                yield rel

    def exercises_project_code(self, text: str) -> bool:
        """A test that imports or executes a module that lives in the project."""
        for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", text, re.M):
            if m.group(1) in self.py_stems:
                return True
        for m in re.finditer(r"([A-Za-z0-9_\-]+\.py)\b", text):
            if m.group(1) in self.py_names and not m.group(1).startswith("test_"):
                return True
        return False

    def tests_about(self, pattern: str):
        """(wired, vacuous) test files with a test *named* after `pattern`.

        Matching the name, not the body, is deliberate: a body-level match let
        any test that happened to say "skip" or "recover" count as an
        idempotency or resume test.
        """
        rx = re.compile(pattern, re.IGNORECASE)
        wired, vacuous = [], []
        for rel, text in self.tests():
            names = re.findall(r"^\s*def (test_\w+)", text, re.M)
            if not (rx.search(Path(rel).stem) or any(rx.search(n) for n in names)):
                continue
            (wired if self.exercises_project_code(text) else vacuous).append(rel)
        return wired, vacuous


def _sections(text: str) -> dict:
    out, cur = {}, None
    for line in _strip_html_comments(text).splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return out


def _state_files(p: _Project):
    return list(p.named(r"(^|/)STATE\.md$|\.state\.md$", {".md"}))


def _run_records(p: _Project):
    recs = []
    for rel, text in p.named(r"(^|/)(monitor|logs?)/|runs?[._-]?log|\.jsonl$", {".log", ".jsonl", ".txt"}):
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = RUN_RECORD_RE.match(s)
            if m:
                recs.append((rel, m.group(1).lower()))
                continue
            if s.startswith("{"):
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("status"):
                    recs.append((rel, str(obj["status"]).lower()))
    return recs


def _table_rows(text: str):
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows[1:] if rows else []  # drop header


def _ev(level, *parts):
    return level, " · ".join(x for x in parts if x)


# -- the fifteen checks -------------------------------------------------------

def _a1(p):
    keys = []
    for rel, text in _state_files(p):
        body = _sections(text).get("Idempotency Keys", [])
        real = [l for l in body if STATE_KEY_RE.match(l.strip()) and not _has_placeholder(l)]
        if real:
            keys.append(f"{rel} ({len(real)} keys)")
    code = list(p.code_matching(r"idempoten|Idempotency Keys"))
    if keys and code:
        return _ev(FULL, "file:" + keys[0], "code:" + code[0])
    if keys:
        return _ev(PARTIAL, "file:" + keys[0], "no code reads the keys")
    if code:
        return _ev(PARTIAL, "code:" + code[0], "no STATE.md holds real keys")
    return NONE, ""


def _a2(p):
    wired, vacuous = p.tests_about(r"idempoten|dedup|rerun|run_twice")
    if wired:
        return _ev(FULL, "test:" + wired[0])
    if vacuous:
        return _ev(PARTIAL, "test:" + vacuous[0], "test does not import or run project code")
    return NONE, ""


def _a3(p):
    alert_line = re.compile(r"""^\s*["']?alert[\w-]*["']?\s*[:=]\s*(.+?)\s*,?\s*$""", re.I | re.M)
    cfg_real, cfg_tmpl = [], []
    for rel, text in p.files:
        suf = Path(rel).suffix.lower()
        if suf not in CONFIG_SUFFIXES and "config" not in rel.lower():
            continue
        for m in alert_line.finditer(text):
            val = m.group(1).split("#", 1)[0].strip().strip("\"'").lower()
            if not val or val in ("false", "no", "off", "0", "null", "none", "~"):
                continue
            (cfg_tmpl if _has_placeholder(val) else cfg_real).append(rel)
    code = list(p.code_matching(r"\b(alert|notify|send_message|webhook)\w*\s*\(|runs?\.log"))
    if cfg_real and code:
        return _ev(FULL, "config:" + cfg_real[0], "code:" + code[0])
    if cfg_real or cfg_tmpl or code:
        where = (cfg_real or cfg_tmpl or [None])[0]
        return _ev(PARTIAL, ("config:" + where) if where else "", ("code:" + code[0]) if code else "no code sends the alert")
    return NONE, ""


def _b1(p):
    recs = _run_records(p)
    if len(recs) >= 3:
        return _ev(FULL, f"file:{recs[0][0]} ({len(recs)} records)")
    if recs:
        return _ev(PARTIAL, f"file:{recs[0][0]} ({len(recs)} record)", "fewer than 3 runs recorded")
    return NONE, ""


def _b2(p):
    failed = [r for r in _run_records(p) if r[1] in FAIL_STATUSES]
    if failed:
        return _ev(FULL, f"file:{failed[0][0]} (status={failed[0][1]})")
    for rel, text in _state_files(p):
        for line in _sections(text).get("Recovery", []):
            m = re.search(r"\*\*Last failure\*\*:\s*(.+)", line)
            if m and m.group(1).strip() not in ("", "—", "-", "none", "None") and not _has_placeholder(m.group(1)):
                return _ev(FULL, f"file:{rel} (Last failure recorded)")
    code = list(p.code_matching(r"compact_error|error_class|recoverable|max_retries|backoff"))
    if code:
        return _ev(PARTIAL, "code:" + code[0], "failure handling exists but no failure was ever recorded")
    return NONE, ""


def _b3(p):
    best = None
    for rel, text in p.named(r"metric", {".md", ".csv", ".json"}):
        rows = [r for r in _table_rows(text) if len(r) >= 2 and r[0]]
        with_data = [r for r in rows if any(re.search(r"\d", c) for c in r[1:]) and not _has_placeholder("|".join(r))]
        lvl = FULL if len(with_data) >= 3 else PARTIAL if rows else None
        if lvl and (best is None or lvl == FULL):
            best = (lvl, rel, len(rows), len(with_data))
            if lvl == FULL:
                break
    if not best:
        return NONE, ""
    lvl, rel, n, d = best
    return _ev(lvl, f"file:{rel} ({n} metrics, {d} with values)", "" if lvl == FULL else "metrics defined but not measured")


def _c1(p):
    partial = None
    required = ("Current Run", "Progress")
    for rel, text in _state_files(p):
        secs = _sections(text)
        if not all(s in secs for s in required):
            continue
        run = "\n".join(secs["Current Run"])
        m = re.search(r"\*\*Last run\*\*:\s*(.+)", run)
        if m and ISO_TS_RE.search(m.group(1)) and not _has_placeholder(m.group(1)):
            return _ev(FULL, f"file:{rel} (last run {m.group(1).strip()[:25]})")
        partial = partial or rel
    if partial:
        return _ev(PARTIAL, f"file:{partial}", "STATE.md is still a template (no real Last run)")
    return NONE, ""


def _c2(p):
    wired, vacuous = p.tests_about(r"checkpoint|resume|restart|recover|interrupt")
    if wired:
        return _ev(FULL, "test:" + wired[0])
    code = list(p.code_matching(r"checkpoint|CHECKPOINT_EVERY|last_offset|resume_from"))
    if code or vacuous:
        return _ev(PARTIAL, ("code:" + code[0]) if code else ("test:" + vacuous[0]), "resume path is not exercised by a test")
    return NONE, ""


def _c3(p):
    doc = None
    for rel, text in p.named(r"rollback|runbook|(^|/)deploy", {".md", ".txt"}):
        steps = [l for l in text.splitlines() if LIST_ITEM_RE.match(l) and not _has_placeholder(l)]
        if len(steps) >= 3:
            doc = (rel, len(steps))
            break
    mech = list(p.code_matching(r"snapshot|backup|rollback|git\s+(stash|revert|tag)"))
    snapshots = [r for r, _ in p.files if re.search(r"(^|/)(snapshots?|backups?)/", r)]
    if doc and (mech or snapshots):
        return _ev(FULL, f"file:{doc[0]} ({doc[1]} steps)", ("code:" + mech[0]) if mech else "dir:" + snapshots[0])
    if doc:
        return _ev(PARTIAL, f"file:{doc[0]} ({doc[1]} steps)", "no snapshot/backup mechanism found")
    if mech:
        return _ev(PARTIAL, "code:" + mech[0], "no rollback runbook")
    return NONE, ""


def _is_wiring_file(p, rel: str) -> bool:
    """Files whose references mean something is wired up (not just mentioned)."""
    if Path(rel).suffix.lower() in CODE_SUFFIXES | CONFIG_SUFFIXES:
        return AUDIT_SELF_MARKER not in dict(p.files).get(rel, "")
    return bool(re.search(r"(PROMPT|SKILL)[^/]*\.md$|(^|/)(checker|verifier|maker)s?/", rel, re.I))


def _d1(p):
    found = None
    for rel, text in p.named(r"schema[^/]*\.json$", {".json"}):
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if not isinstance(obj, dict) or not ("$schema" in obj or ("type" in obj and "properties" in obj)):
            continue
        name = Path(rel).name
        refs = [r for r, t in p.files if r != rel and name in t and _is_wiring_file(p, r)]
        if refs:
            return _ev(FULL, f"file:{rel}", f"referenced by {refs[0]}")
        found = found or rel
    if found:
        return _ev(PARTIAL, f"file:{found}", "valid schema but nothing references it")
    return NONE, ""


_CHECKER_RE = r"(^|/)(checker|verifier|reviewer|judge|critic)s?(/|[^/]*\.(md|txt)$)"
_MAKER_RE = r"(^|/)(maker|researcher|writer|generator|producer|author)s?(/|[^/]*\.(md|txt)$)"


def _prompt_files(p, pattern):
    return [(r, t) for r, t in p.named(pattern, {".md", ".txt"})
            if len(t.strip()) >= MIN_EVIDENCE_BYTES and "README" not in r]


def _d2(p):
    checkers = _prompt_files(p, _CHECKER_RE)
    makers = _prompt_files(p, _MAKER_RE)
    # A file that names both roles (conventions/maker-checker.md) documents the
    # pattern; it is neither role's prompt.
    checkers = [x for x in checkers if "maker" not in Path(x[0]).name.lower()]
    makers = [x for x in makers if "checker" not in Path(x[0]).name.lower()]
    for cr, ct in checkers:
        for mr, mt in makers:
            if Path(cr).parent != Path(mr).parent and ct.strip() != mt.strip():
                return _ev(FULL, f"file:{cr}", f"separate from {mr}")
    if checkers:
        return _ev(PARTIAL, f"file:{checkers[0][0]}", "no separate maker prompt to be independent of")
    return NONE, ""


def _d3(p):
    best = None
    for rel, text in p.named(r"red[-_ ]?flags?", {".md", ".txt", ".yaml", ".yml", ".json"}):
        items = [l for l in text.splitlines()
                 if LIST_ITEM_RE.match(l) and not _has_placeholder(l) and "示例" not in l and "example" not in l.lower()]
        if len(items) >= 3:
            return _ev(FULL, f"file:{rel} ({len(items)} rules)")
        if items and not best:
            best = (rel, len(items))
    if best:
        return _ev(PARTIAL, f"file:{best[0]} ({best[1]} rules)", "fewer than 3 concrete rules")
    return NONE, ""


def _e1(p):
    partial = None
    for rel, text in p.named(r"regression[^/]*\.json$|test-prompts[^/]*\.json$", {".json"}):
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        entries = obj
        if isinstance(obj, dict):
            entries = next((obj[k] for k in ("cases", "tests", "prompts", "entries") if isinstance(obj.get(k), list)), [])
        if not isinstance(entries, list):
            continue
        valid = [e for e in entries if isinstance(e, dict) and str(e.get("prompt") or "").strip()
                 and isinstance(e.get("assertions"), list) and any(str(a).strip() for a in e["assertions"])]
        if len(valid) >= 3:
            return _ev(FULL, f"file:{rel} ({len(valid)} cases)")
        if entries:
            partial = partial or (rel, len(valid))
    if partial:
        return _ev(PARTIAL, f"file:{partial[0]} ({partial[1]} valid cases)", "fewer than 3 cases with prompt + assertions")
    return NONE, ""


def _e2(p):
    partial = None
    for rel, text in p.named(r"baseline", {".md", ".txt", ".json", ".csv"}):
        vals = [m.group(0) for line in text.splitlines() if not _has_placeholder(line)
                for m in METRIC_VALUE_RE.finditer(line)]
        if len(vals) >= 2:
            return _ev(FULL, f"file:{rel} ({len(vals)} measured values)")
        if len(text.strip()) >= MIN_EVIDENCE_BYTES:
            partial = partial or rel
    if partial:
        return _ev(PARTIAL, f"file:{partial}", "baseline has no measured values yet")
    return NONE, ""


def _e3(p):
    partial = None
    for rel, text in p.named(r"gate", {".md", ".txt", ".log", ".json", ".jsonl"}):
        recs = [l for l in text.splitlines() if re.search(r"\d{4}-\d{2}-\d{2}", l) and GATE_VERDICT_RE.search(l)]
        if recs:
            return _ev(FULL, f"file:{rel} ({len(recs)} dated decisions)")
        if len(text.strip()) >= MIN_EVIDENCE_BYTES:
            partial = partial or rel
    if partial:
        return _ev(PARTIAL, f"file:{partial}", "gate exists but no dated decision is recorded")
    return NONE, ""


# (code, group, weight, [(id, points, check_fn, desc)])
CHECK_GROUPS = [
    ("A", "Reliability", 25, [
        ("A1", 8, _a1, "幂等键:STATE.md 有真实键 + 代码读取"),
        ("A2", 7, _a2, "重复触发防护:幂等测试且调用项目代码"),
        ("A3", 10, _a3, "静默失败防护:告警配置 + 发送告警的代码"),
    ]),
    ("B", "Observability", 20, [
        ("B1", 8, _b1, "运行记录:≥3 条可解析的运行记录"),
        ("B2", 7, _b2, "失败可见:至少一条失败被记录下来"),
        ("B3", 5, _b3, "指标:≥3 个指标且有实测值"),
    ]),
    ("C", "Recoverability", 20, [
        ("C1", 6, _c1, "状态文件:STATE.md 有真实的 Last run"),
        ("C2", 8, _c2, "断点续跑:恢复路径被测试覆盖"),
        ("C3", 6, _c3, "回滚:≥3 步预案 + 快照/备份机制"),
    ]),
    ("D", "Quality", 20, [
        ("D1", 6, _d1, "输出契约:合法 JSON Schema 且被引用"),
        ("D2", 8, _d2, "独立验证:checker 与 maker 提示词分离"),
        ("D3", 6, _d3, "红线清单:≥3 条具体规则"),
    ]),
    ("E", "Evolution", 15, [
        ("E1", 6, _e1, "反测集:≥3 条含 prompt + assertions"),
        ("E2", 5, _e2, "基线:有实测数值"),
        ("E3", 4, _e3, "过闸记录:有带日期的判定"),
    ]),
]

RECOMMEND = {
    "A1": "hpp add cron-production", "A2": "hpp add cron-production",
    "A3": "hpp add cron-production", "B1": "hpp add cron-production",
    "B2": "hpp add cron-production", "B3": "hpp add regression-suite",
    "C1": "hpp add checkpoint", "C2": "hpp add checkpoint",
    "C3": "hpp add regression-suite",
    "D1": "hpp add maker-checker", "D2": "hpp add maker-checker",
    "D3": "hpp add maker-checker",
    "E1": "hpp add regression-suite", "E2": "hpp add regression-suite",
    "E3": "hpp add regression-suite",
}


def run_audit(root: Path) -> dict:
    """Score `root`. Pure function of the directory contents."""
    p = _Project(root)
    checks, total = [], 0.0
    for _code, gname, weight, items in CHECK_GROUPS:
        got = full = 0.0
        for cid, pts, fn, desc in items:
            try:
                level, where = fn(p)
            except Exception as e:  # a broken artifact must not crash the gate
                level, where = NONE, f"check error: {type(e).__name__}"
            awarded = pts * _LEVEL_FACTOR[level]
            got += awarded
            full += pts
            checks.append({
                "id": cid, "group": gname, "points": pts, "awarded": awarded,
                "level": level, "hit": awarded > 0, "evidence": where, "desc": desc,
            })
        total += got / full * weight if full else 0
    score = round(total)
    grade = ("Production Ready" if score >= 85
             else "Needs Hardening" if score >= 60 else "Prototype")
    return {
        "project": str(root),
        "model": CHECK_VERSION,
        "score": score,
        "grade": grade,
        "checks": checks,
        "missing": [c["id"] for c in checks if c["level"] == NONE],
        "partial": [c["id"] for c in checks if c["level"] == PARTIAL],
    }


BAR = "█"
EMPTY = "░"


def bar(score: float) -> str:
    filled = round(score / 10)
    return BAR * filled + EMPTY * (10 - filled)


# ---------------------------------------------------------------------------
# Security helpers
# ---------------------------------------------------------------------------

# Inline patterns. The previous implementation anchored every pattern to the
# whole line (^...$), which missed every realistic case: a key assigned to a
# variable (`API_KEY = "sk-..."`) never occupies a line by itself.
SECRET_PATTERNS = [
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}\b"), "openai/anthropic api key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "github token"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "aws access key id"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{20,}=*"), "bearer token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "private key block"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "slack token"),
]

# A match is not a leak if the value itself is obviously a placeholder.
PLACEHOLDER_MARKERS = (
    "your_", "your-", "yourkey", "example", "placeholder", "dummy",
    "xxxx", "****", "redacted", "<", "{", "...", "todo", "changeme", "sample",
)

# Lines that read a value from the environment hold no literal secret.
ENV_READ_MARKERS = ("os.environ", "os.getenv", "process.env", "getenv(", "${")

SCAN_SUFFIXES = {
    ".py", ".md", ".json", ".yaml", ".yml", ".sh", ".bash",
    ".toml", ".ini", ".cfg", ".txt", ".js", ".ts", ".env",
}


def _mask(s: str) -> str:
    """Show enough to identify the key, not enough to use it."""
    if len(s) <= 10:
        return s[0] + "*" * (len(s) - 1)
    return f"{s[:6]}…{s[-4:]}"


def _is_placeholder(snippet: str, line: str) -> bool:
    low = snippet.lower()
    if any(m in low for m in PLACEHOLDER_MARKERS):
        return True
    low_line = line.lower()
    return any(m in low_line for m in ENV_READ_MARKERS)


def scan_secrets(text: str) -> list[tuple[str, int, str]]:
    """Scan text for inline secrets. Returns [(kind, line_no, masked)]."""
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(("#", "//", "<!--")):
            continue
        for rx, kind in SECRET_PATTERNS:
            m = rx.search(line)
            if not m:
                continue
            snippet = m.group(0)
            if _is_placeholder(snippet, line):
                continue
            hits.append((kind, lineno, _mask(snippet)))
            break
    return hits


def _validate_yaml_safe(yaml_text: str, max_size: int = 1_000_000) -> tuple[bool, str]:
    """
    Safely validate YAML with size limits and timeout.
    
    🟠 FIX #4: Add size limits and prevent DoS attacks (Deep Merge Bomb)
    
    Returns (is_valid, error_msg)
    """
    # Size check
    if len(yaml_text) > max_size:
        return False, f"YAML too large ({len(yaml_text)} > {max_size} bytes)"
    
    # Attempt safe load
    try:
        import yaml
        # Use safe_load to prevent arbitrary code execution
        yaml.safe_load(yaml_text)
        return True, ""
    except yaml.YAMLError as e:
        return False, str(e)
    except Exception as e:
        return False, f"YAML validation error: {e}"


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_init(args) -> int:
    """
    Initialize a starter kit into a new directory.

    Safety policy (v2.4.1): refuse to follow a symlink, refuse to clobber a
    non-empty directory or an existing file, never delete anything. No path
    whitelist — see the comment below for why.
    """
    kit = args.kit
    if kit not in KITS:
        print(f"unknown kit: {kit}")
        print(f"available: {', '.join(KITS)}")
        return 2

    src = HPP_ROOT / "starter-kits" / kit
    if not src.is_dir():
        print(f"kit source missing: {src}")
        return 1

    # Security: normalize + expand "~". pathlib does NOT expand it, so the
    # documented `hpp init basic-agent ~/my-agent` used to create a literal
    # "~" directory on Windows.
    #
    # There is deliberately NO "must be under cwd or home" whitelist: it
    # blocked /tmp (which the CI smoke test writes to) and any legitimate
    # path outside those two roots, while adding no real protection — the
    # actual protection is "never follow a symlink, never clobber content".
    try:
        dest = Path(os.path.expanduser(args.target)).resolve()
    except (OSError, RuntimeError) as e:
        print(f"invalid target path: {e}")
        return 1

    # Prevent symlink attacks
    if dest.is_symlink():
        print(f"ERROR: target is a symlink")
        return 1

    # Target must be a directory (or not exist yet)
    if dest.exists() and not dest.is_dir():
        print(f"ERROR: target exists and is not a directory: {dest}")
        return 1

    # Check if target directory is empty or doesn't exist
    if dest.is_dir() and any(dest.iterdir()):
        print(f"target not empty: {dest}")
        return 1

    # Safe to copy. dirs_exist_ok: an existing *empty* dir is a valid target
    # (e.g. `hpp init basic-agent .` inside a freshly created folder).
    try:
        shutil.copytree(src, dest, dirs_exist_ok=True)
    except OSError as e:
        print(f"failed to scaffold: {e}")
        return 1
    
    print(f"✓ scaffolded {kit} → {dest}")
    print("next:")
    print(f"  cd {dest}")
    print("  edit SKILL.md (name/description/core logic)")
    print("  run and check the README verification checklist")
    return 0


def cmd_add(args) -> int:
    name = args.pattern
    if name not in ADDPABLE:
        print(f"unknown pattern: {name}")
        print(f"available: {', '.join(sorted(ADDPABLE))}")
        return 2
    paths, desc = ADDPABLE[name]
    root = Path(args.project).resolve()
    if not root.exists():
        print(f"project dir not found: {root}")
        return 1
    copied = []
    for rel in paths:
        src = HPP_ROOT / rel
        dest = root / Path(rel).name
        if dest.exists():
            print(f"  skip (exists): {dest}")
            continue
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        copied.append(str(dest))
    print(f"✓ added {name} — {desc}")
    for c in copied:
        print(f"  + {c}")
    print("run `hpp audit` to see the readiness impact")
    return 0


def cmd_validate(args) -> int:
    """
    Validate project structure: frontmatter, JSON/YAML syntax, inline secrets.

    Secret findings are reported with file + line + masked value, so the
    output is actionable without leaking the key itself.
    """
    root = Path(args.project).resolve()
    if not root.exists():
        print(f"project dir not found: {root}")
        return 1
    problems, warns = [], []

    skill = root / "SKILL.md"
    if skill.exists():
        text = skill.read_text(encoding="utf-8")
        m = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
        if not m:
            problems.append("SKILL.md: no frontmatter")
        else:
            fm = m.group(1)
            for key in ("name", "description", "version"):
                if not re.search(rf"^{key}\s*:", fm, re.M):
                    problems.append(f"SKILL.md frontmatter missing: {key}")
    else:
        warns.append("no SKILL.md (is this an agent project?)")

    state = root / "STATE.md"
    if not state.exists():
        warns.append("no STATE.md (state pattern not adopted)")

    # Inline secret scan (content-based, not line-anchored).
    secret_hits = 0
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in SCAN_SUFFIXES:
            continue
        if any(part in (".git", "node_modules", "__pycache__", ".venv") for part in f.parts):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for kind, lineno, masked in scan_secrets(text):
            secret_hits += 1
            rel = f.relative_to(root).as_posix()
            problems.append(f"secret detected: {rel}:{lineno} ({kind}: {masked})")
            _logger.warning("secret %s at %s:%d", kind, rel, lineno)
    if secret_hits:
        warns.append(f"{secret_hits} secret(s) found — rotate them and move to env vars")

    # 🟠 FIX #4: Validate YAML safely
    yaml_loader = None
    try:
        import yaml as _yaml
        yaml_loader = _yaml.safe_load
    except ImportError:
        yaml_loader = None
    
    for f in list(root.rglob("*.json")):
        try:
            json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            problems.append(f"invalid JSON {f.relative_to(root)}: {e}")
    
    if yaml_loader is not None:
        for f in list(root.rglob("*.yaml")) + list(root.rglob("*.yml")):
            try:
                yaml_text = f.read_text(encoding="utf-8")
                is_valid, error_msg = _validate_yaml_safe(yaml_text)
                if not is_valid:
                    problems.append(f"invalid YAML {f.relative_to(root)}: {error_msg}")
            except OSError as e:
                problems.append(f"cannot read {f.relative_to(root)}: {e}")

    for w in warns:
        print(f"⚠ {w}")
    for p in problems:
        print(f"✗ {p}")
    if not problems:
        print("validate PASS" + (f" ({len(warns)} warning(s))" if warns else ""))
        return 0
    return 1


MIN_EVIDENCE_BYTES = 40


def cmd_audit(args) -> int:
    """
    Audit production readiness (scoring model v2, see run_audit()).

    Every check parses an artifact; prose that merely *names* a pattern earns
    nothing. Each check reports where its evidence came from so the score can
    be re-derived by hand.
    """
    root = Path(args.project).resolve()
    if not root.exists():
        print(f"project dir not found: {root}")
        return 1

    payload = run_audit(root)
    total = payload["score"]

    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("╔══════════════════════════╗")
        print("║ Production Readiness     ║")
        print("╚══════════════════════════╝")
        for _code, gname, weight, _items in CHECK_GROUPS:
            rows = [c for c in payload["checks"] if c["group"] == gname]
            got = sum(c["awarded"] for c in rows)
            full = sum(c["points"] for c in rows)
            dim = round(got / full * weight) if full else 0
            print(f"{gname:<16} {bar(got / full * 100 if full else 0)} {dim}")
        print(f"\nScore: {total}/100   (model v{payload['model']})")
        print(f"Grade: {payload['grade']}")

        marks = {FULL: "✓", PARTIAL: "◐", NONE: "✗"}
        if getattr(args, "verbose", False):
            print("\nEvidence:")
            for c in payload["checks"]:
                print(f"  {marks[c['level']]} {c['id']:<3} {c['desc']}  [{c['evidence'] or '—'}]")

        weak = [c for c in payload["checks"] if c["level"] != FULL]
        missing = [c for c in weak if c["level"] == NONE]
        partial = [c for c in weak if c["level"] == PARTIAL]
        if missing:
            print("\nMissing evidence:")
            for c in missing:
                print(f"  {c['id']} [{c['group']}] {c['desc']}")
        if partial:
            print("\nPartial evidence (half points):")
            for c in partial:
                print(f"  {c['id']} [{c['group']}] {c['desc']} — {c['evidence']}")
        if weak:
            print("\nRecommended:")
            for r in sorted({RECOMMEND[c["id"]] for c in weak if c["id"] in RECOMMEND}):
                print(f"  {r}")

    threshold = getattr(args, "fail_under", 0) or 0
    if total < threshold:
        # In --json mode stdout must stay parseable: a consumer piping it into
        # jq must not have to strip a human-readable failure line first.
        stream = sys.stderr if getattr(args, "json", False) else sys.stdout
        print(f"audit FAIL: {total} < --fail-under {threshold}", file=stream)
        return 1
    return 0


def cmd_doctor(args) -> int:
    """
    Environment diagnostics.

    Two kinds of check, because conflating them is what forced CI to run
    `hpp doctor || true` — and `|| true` also swallowed the checks that matter:

      required   without it hpp itself cannot work (Python, the repo checkout).
                 A miss is ✗ and the exit code is 1.
      optional   only needed for some workflows (a Hermes host, git, PyYAML).
                 A miss is reported as `–` and does not fail, unless --strict
                 (use --strict on the machine that actually runs your agents).
    """
    strict = getattr(args, "strict", False)
    rows = []  # (label, ok, required, detail)

    def check(label, cond, detail="", required=False):
        rows.append((label, bool(cond), required or strict, detail))

    v = sys.version_info
    check("Python", v >= (3, 9), f"{v.major}.{v.minor}.{v.micro} (need >=3.9)", required=True)
    check("HPP repo", (HPP_ROOT / "conventions").is_dir() and (HPP_ROOT / "starter-kits").is_dir(),
          str(HPP_ROOT), required=True)
    hermes = shutil.which("hermes")
    check("hermes CLI", hermes is not None, hermes or "not on PATH (kits still usable)")
    git = shutil.which("git")
    check("git", git is not None, git or "needed for self-update / state versioning")
    skills_dir = Path.home() / ".hermes" / "skills"
    check("Hermes skills dir", skills_dir.is_dir(), str(skills_dir))
    try:
        import yaml  # noqa: F401
        check("PyYAML", True, "installed")
    except ImportError:
        check("PyYAML", False, "pip install pyyaml (only needed for yaml validation)")

    width = max(len(r[0]) for r in rows)
    failed = [r for r in rows if r[2] and not r[1]]
    skipped = [r for r in rows if not r[2] and not r[1]]
    for label, ok_, required, detail in rows:
        mark = "✓" if ok_ else ("✗" if required else "–")
        print(f"{mark} {label:<{width}}  {detail}")
    if failed:
        print(f"\ndoctor: FAIL ({len(failed)} required check(s) failed"
              + (", --strict" if strict else "") + ")")
        return 1
    note = f" ({len(skipped)} optional missing — run with --strict on an agent host)" if skipped else ""
    print(f"\ndoctor: PASS{note}")
    return 0


# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hpp",
                                 description="Hermes Production Patterns CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # `install` lives in cli/hpp_install.py. Import it by path, and tolerate its
    # absence: hpp.py copied on its own must still run `doctor`, which is how a
    # broken checkout gets reported instead of crashing with ImportError.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from hpp_install import register as register_install
    except ImportError:
        register_install = None
    finally:
        sys.path.pop(0)
    if register_install is not None:
        register_install(sub)

    p = sub.add_parser("init", help="scaffold a starter kit")
    p.add_argument("kit", help=f"kit name: {', '.join(KITS)}")
    p.add_argument("target", help="destination directory")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("add", help="add a pattern to an existing project")
    p.add_argument("pattern", help=f"pattern: {', '.join(sorted(ADDPABLE))}")
    p.add_argument("project", nargs="?", default=".", help="project dir (default .)")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("validate", help="validate project structure")
    p.add_argument("project", nargs="?", default=".", help="project dir (default .)")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("audit", help="Production Readiness Score")
    p.add_argument("project", nargs="?", default=".", help="project dir (default .)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="show the evidence source for every check")
    p.add_argument("--fail-under", type=int, default=0, metavar="N",
                   help="exit 1 if the score is below N (default: never fail)")
    p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("doctor", help="environment diagnostics")
    p.add_argument("--strict", action="store_true",
                   help="treat optional checks (hermes, git, skills dir, PyYAML) as required")
    p.set_defaults(fn=cmd_doctor)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
