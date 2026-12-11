#!/usr/bin/env python3
"""Maker/Checker handoff — one writer per file, every file written once.

Why this exists: the earlier design passed data between Maker and Checker
through STATE.md. That is failure case #3 in this repo
(examples/failures/concurrent-state-conflict.md): two agents doing
read-modify-write on one shared file will eventually overwrite each other.

The contract here removes the shared file instead of locking it:

    runs/<run_id>/draft.v<N>.json     written by the Maker only
    runs/<run_id>/verdict.v<N>.json   written by the Checker only (judges draft.v<N>)
    STATE.md                          written by the orchestrator only

  * Every artifact is created with O_EXCL: it can be written once and never
    overwritten. A second write fails loudly instead of winning a race.
  * A verdict records the sha256 of the draft it judged. If the draft bytes
    no longer match, the verdict is stale and `decide` escalates.
  * Neither agent reads or writes STATE.md. The orchestrator calls `decide`,
    then records the outcome in STATE.md itself — a single writer.

Commands:

    publish --role maker   --run-id R < draft.json     -> creates draft.v<next>
    publish --role checker --run-id R < verdict.json   -> creates verdict.v<latest>
    decide  --run-id R [--max-revisions 2]             -> what the orchestrator does next

`decide` exit codes: 0 PASS (deliver) · 10 REVISE (send verdict to Maker) ·
11 WAIT (an agent has not published yet) · 20 ESCALATE (human) · 2 usage error.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

# Payloads arrive on stdin as UTF-8 regardless of the console code page
# (cp1252 on an en-US Windows runner would mangle every Chinese issue line).
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
DEFAULT_RUNS = HERE.parent / "runs"
DEFAULT_MAX_REVISIONS = 2  # matches checker/feedback.template.md: 上限 2

PASS, REVISE, WAIT, ESCALATE = "PASS", "REVISE", "WAIT", "ESCALATE"
EXIT = {PASS: 0, REVISE: 10, WAIT: 11, ESCALATE: 20}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
VERSION_RE = re.compile(r"^(draft|verdict)\.v(\d+)\.json$")


class HandoffError(Exception):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_dir(runs: Path, run_id: str) -> Path:
    if not RUN_ID_RE.match(run_id or ""):
        raise HandoffError(f"invalid run id {run_id!r} (letters, digits, _ . - ; max 64)")
    return Path(runs) / run_id


def versions(d: Path, kind: str) -> list:
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        m = VERSION_RE.match(p.name)
        if m and m.group(1) == kind:
            out.append(int(m.group(2)))
    return sorted(out)


def _create_once(path: Path, data: bytes) -> None:
    """Write `data` to a path that must not exist yet. Never overwrites.

    Mode "x" is exclusive create (O_CREAT | O_EXCL): if two writers race, the
    second one gets FileExistsError instead of silently winning.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "xb") as f:
            f.write(data)
    except FileExistsError:
        raise HandoffError(f"{path.name} already exists — artifacts are write-once")


def publish(runs: Path, run_id: str, role: str, payload: dict) -> Path:
    d = run_dir(runs, run_id)
    drafts = versions(d, "draft")
    verdicts = versions(d, "verdict")

    if role == "maker":
        n = (drafts[-1] + 1) if drafts else 1
        if drafts and drafts[-1] not in verdicts:
            raise HandoffError(f"draft.v{drafts[-1]} has not been judged yet; "
                               "the Maker may not publish another draft")
        if drafts:
            last = json.loads((d / f"verdict.v{drafts[-1]}.json").read_text(encoding="utf-8"))
            if last.get("verdict") == PASS:
                raise HandoffError(f"draft.v{drafts[-1]} already PASSED; this run is closed")
        path = d / f"draft.v{n}.json"
        body = dict(payload)
    elif role == "checker":
        if not drafts:
            raise HandoffError("no draft to judge")
        n = drafts[-1]
        verdict = str(payload.get("verdict", "")).upper()
        if verdict not in (PASS, "FAIL"):
            raise HandoffError("verdict must be PASS or FAIL")
        if verdict == "FAIL" and not payload.get("issues"):
            raise HandoffError("a FAIL verdict must list `issues` (see feedback.template.md)")
        draft_bytes = (d / f"draft.v{n}.json").read_bytes()
        path = d / f"verdict.v{n}.json"
        body = dict(payload, verdict=verdict, draft=f"draft.v{n}.json",
                    draft_sha256=_sha256(draft_bytes))
    else:
        raise HandoffError("role must be maker or checker")

    _create_once(path, json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8"))
    return path


def decide(runs: Path, run_id: str, max_revisions: int = DEFAULT_MAX_REVISIONS) -> dict:
    d = run_dir(runs, run_id)
    drafts = versions(d, "draft")
    verdicts = versions(d, "verdict")
    if not drafts:
        return {"decision": WAIT, "waiting_for": "maker", "revision": 0}
    n = drafts[-1]
    if n not in verdicts:
        return {"decision": WAIT, "waiting_for": "checker", "revision": n}
    if set(verdicts) - set(drafts):
        return {"decision": ESCALATE, "revision": n, "reason": "verdict without a matching draft"}

    v = json.loads((d / f"verdict.v{n}.json").read_text(encoding="utf-8"))
    actual = _sha256((d / f"draft.v{n}.json").read_bytes())
    if v.get("draft_sha256") != actual:
        return {"decision": ESCALATE, "revision": n,
                "reason": f"draft.v{n} changed after it was judged (stale verdict)"}
    if v.get("verdict") == PASS:
        return {"decision": PASS, "revision": n, "deliver": f"draft.v{n}.json"}
    if n >= 1 + max_revisions:
        return {"decision": ESCALATE, "revision": n,
                "reason": f"still FAIL after {max_revisions} revisions"}
    return {"decision": REVISE, "revision": n, "feedback": f"verdict.v{n}.json"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Maker/Checker write-once handoff.")
    ap.add_argument("--runs", default=str(DEFAULT_RUNS), help="runs directory")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--role", required=True, choices=["maker", "checker"])
    p.add_argument("--run-id", required=True)
    p.add_argument("--file", help="read the JSON payload from this file instead of stdin")
    p = sub.add_parser("decide")
    p.add_argument("--run-id", required=True)
    p.add_argument("--max-revisions", type=int, default=DEFAULT_MAX_REVISIONS)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "publish":
            raw = (Path(args.file).read_text(encoding="utf-8") if args.file
                   else sys.stdin.read())
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise HandoffError("payload must be a JSON object")
            path = publish(Path(args.runs), args.run_id, args.role, payload)
            print(json.dumps({"published": path.name}, ensure_ascii=False))
            return 0
        out = decide(Path(args.runs), args.run_id, args.max_revisions)
    except (HandoffError, ValueError, OSError) as e:
        print(f"handoff: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return EXIT[out["decision"]]


if __name__ == "__main__":
    sys.exit(main())
