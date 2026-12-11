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


def seen(state: Path, step: str, key: str) -> bool:
    _check_token("step", step)
    _check_token("key", key)
    return (step, key) in read_keys(Path(state).read_text(encoding="utf-8"))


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
    if (step, key) in read_keys(text):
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
    args = ap.parse_args(argv)
    try:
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
