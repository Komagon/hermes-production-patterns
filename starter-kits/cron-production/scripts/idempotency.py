#!/usr/bin/env python3
"""Idempotency gate for a cron job — the Pre-flight check, as code.

SKILL.md used to say "读 STATE.md,取 Idempotency Keys;若 key 已存在 → 退出" and
leave the lookup to the model. A model that misreads one line re-processes a
batch; a string comparison does not. So the lookup and the write live here:

    python scripts/idempotency.py check  --state STATE.md --step fetch --key 2026-12-11-001
        exit 0   not seen yet → run the batch
        exit 10  already done → skip this run (not an error)
    python scripts/idempotency.py record --state STATE.md --step fetch --key 2026-12-11-001
        appends `- YYYY-MM-DD: fetch: 2026-12-11-001` to ## Idempotency Keys
        (no-op if already present; exit 0 either way)

    python scripts/idempotency.py prune  --state STATE.md --keep-days 30
        moves keys older than 30 days out of STATE.md into the archive

Retention: STATE.md is read into the model's context on every run, so an
append-only key list makes every run a little more expensive, forever. `prune`
keeps only a recent window in STATE.md and moves the rest to
`idempotency-archive.log` next to it. The archive is consulted by `check` /
`record` / `run_once` but never loaded into context — so pruning shrinks the
prompt without re-opening any batch for re-processing. Order is
archive-first, then rewrite STATE.md: a crash in between leaves a key in both
places, never in neither.

Or from Python: `run_once(state, step, key, work)` runs `work()` only if the key
is new and records the key only after `work()` returns — a batch that crashes
half-way is retried next time instead of being marked done.

Line format matches scripts/validate_state.py in the main repo:
`YYYY-MM-DD: <step>: <key>`, step and key limited to [A-Za-z0-9_.-].
Writes are atomic (temp file + os.replace) and keep every other byte of
STATE.md, including line endings. Only the orchestrator should call `record`
(single writer — see CONTEXT.md ADR-004).
"""

import argparse
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SECTION = "## Idempotency Keys"
ARCHIVE_NAME = "idempotency-archive.log"
DEFAULT_KEEP_DAYS = 30
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(\d{4}-\d{2}-\d{2}):\s*([A-Za-z0-9_.-]+):\s*([A-Za-z0-9_.-]+)\s*$")
NEW, SEEN = 0, 10


class IdempotencyError(Exception):
    pass


def _check_token(name: str, value: str) -> str:
    if not TOKEN_RE.match(value or ""):
        raise IdempotencyError(f"{name} {value!r} must match [A-Za-z0-9_.-]{{1,64}}")
    return value


def _section_bounds(lines):
    """(start, end) indexes of the section body, or None if the heading is missing."""
    for i, line in enumerate(lines):
        if line.rstrip("\r\n").strip() == SECTION:
            end = len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## "):
                    end = j
                    break
            return i + 1, end
    return None


def read_keys(text: str) -> set:
    """{(step, key)} recorded in ## Idempotency Keys. Dates are not part of identity."""
    lines = text.splitlines(keepends=True)
    bounds = _section_bounds(lines)
    if bounds is None:
        raise IdempotencyError(f"STATE.md has no '{SECTION}' section")
    out = set()
    for line in lines[bounds[0]:bounds[1]]:
        m = LINE_RE.match(line)
        if m:
            out.add((m.group(2), m.group(3)))
    return out


def archive_path(state: Path) -> Path:
    return Path(state).with_name(ARCHIVE_NAME)


def read_archive(state: Path) -> set:
    """{(step, key)} moved out of STATE.md by `prune`. Missing archive = empty."""
    p = archive_path(state)
    if not p.is_file():
        return set()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        m = LINE_RE.match(line)
        if m:
            out.add((m.group(2), m.group(3)))
    return out


def seen(state: Path, step: str, key: str) -> bool:
    _check_token("step", step)
    _check_token("key", key)
    if (step, key) in read_keys(Path(state).read_text(encoding="utf-8")):
        return True
    return (step, key) in read_archive(state)


def _atomic_write(path: Path, text: str) -> None:
    tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=str(path.parent),
                                      prefix=".state_tmp_", suffix=".md", delete=False)
    try:
        with tmp:
            tmp.write(text)
        os.replace(tmp.name, path)
    except BaseException:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
        raise


def record(state: Path, step: str, key: str, date: str = "") -> bool:
    """Append the key. Returns False if it was already there (nothing written)."""
    _check_token("step", step)
    _check_token("key", key)
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise IdempotencyError(f"date {date!r} must be YYYY-MM-DD")

    state = Path(state)
    with open(state, encoding="utf-8", newline="") as f:
        text = f.read()
    if (step, key) in read_keys(text) or (step, key) in read_archive(state):
        return False

    lines = text.splitlines(keepends=True)
    start, end = _section_bounds(lines)
    eol = "\r\n" if "\r\n" in text else "\n"
    # Insert after the last non-blank line of the section (keeps the
    # explanatory HTML comment on top and the blank line before the next ##).
    at = start
    for i in range(start, end):
        if lines[i].strip():
            at = i + 1
    if at > 0 and not lines[at - 1].endswith(("\n", "\r")):
        lines[at - 1] += eol
    lines.insert(at, f"- {date}: {step}: {key}{eol}")
    _atomic_write(state, "".join(lines))
    return True


def prune(state: Path, keep_days: int = DEFAULT_KEEP_DAYS, today: str = "") -> int:
    """Move keys dated more than `keep_days` before `today` into the archive.

    Returns the number of keys moved. Lines whose date cannot be parsed, HTML
    comments and everything outside the section are left exactly as they are.
    """
    if keep_days < 1:
        raise IdempotencyError("--keep-days must be >= 1")
    from datetime import date as _date, timedelta
    try:
        now = _date.fromisoformat(today) if today else datetime.now(timezone.utc).date()
    except ValueError:
        raise IdempotencyError(f"today {today!r} must be YYYY-MM-DD")
    cutoff = now - timedelta(days=keep_days)

    state = Path(state)
    with open(state, encoding="utf-8", newline="") as f:
        text = f.read()
    lines = text.splitlines(keepends=True)
    bounds = _section_bounds(lines)
    if bounds is None:
        raise IdempotencyError(f"STATE.md has no '{SECTION}' section")
    start, end = bounds

    moved, keep = [], []
    for i, line in enumerate(lines):
        m = LINE_RE.match(line) if start <= i < end else None
        old = False
        if m:
            try:
                old = _date.fromisoformat(m.group(1)) < cutoff
            except ValueError:
                old = False
        (moved if old else keep).append(line)
    if not moved:
        return 0

    # 1) archive first (append, skip what is already there) ...
    archived = read_archive(state)
    fresh = [l for l in moved if (LINE_RE.match(l).group(2), LINE_RE.match(l).group(3)) not in archived]
    if fresh:
        with open(archive_path(state), "a", encoding="utf-8", newline="\n") as f:
            for l in fresh:
                f.write(l.strip() + "\n")
    # 2) ... then shrink STATE.md atomically.
    _atomic_write(state, "".join(keep))
    return len(moved)


def run_once(state: Path, step: str, key: str, work):
    """Run `work()` unless (step, key) is recorded; record only after success."""
    if seen(state, step, key):
        return "skipped"
    work()
    record(state, step, key)
    return "done"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Idempotency gate (exit 10 = already done).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "record"):
        p = sub.add_parser(name)
        p.add_argument("--state", default="STATE.md")
        p.add_argument("--step", required=True)
        p.add_argument("--key", required=True)
        if name == "record":
            p.add_argument("--date", default="", help="YYYY-MM-DD (default: today, UTC)")
    p = sub.add_parser("prune", help="move old keys from STATE.md to the archive")
    p.add_argument("--state", default="STATE.md")
    p.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS)
    p.add_argument("--today", default="", help="YYYY-MM-DD (default: today, UTC; for tests)")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "prune":
            n = prune(Path(args.state), args.keep_days, args.today)
            print(f"pruned {n} key(s) to {ARCHIVE_NAME}")
            return 0
        if args.cmd == "check":
            done = seen(Path(args.state), args.step, args.key)
            print("seen" if done else "new")
            return SEEN if done else NEW
        added = record(Path(args.state), args.step, args.key, args.date)
        print("recorded" if added else "already recorded")
        return 0
    except (IdempotencyError, OSError) as e:
        print(f"idempotency: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
