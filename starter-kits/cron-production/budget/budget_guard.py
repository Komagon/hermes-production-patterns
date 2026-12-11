#!/usr/bin/env python3
"""Budget guardrail for a cron job — enforced by code, not by the prompt.

The incident this exists for (examples/failures/runaway-cron-tokens.md): a cron
with no iteration cap and no token budget retried 2,341 times overnight. Telling
the model "please stay under budget" does not stop that; a process that exits
non-zero does. So every limit here is checked by this script, and the job's
SKILL.md calls it at three points:

    Pre-flight   python budget/budget_guard.py preflight --run-id RUN
    each step    python budget/budget_guard.py tick --run-id RUN --tokens N [--failed]
    Post-flight  python budget/budget_guard.py status

Exit codes (stable — scripts and SKILL.md depend on them):

    0   proceed. stdout is one JSON line; `status` is normal / warning / degraded
        (degraded also carries the `degrade` block from budget.json)
    2   usage or config error
    20  STOP: period budget exhausted (circuit_broken) — the job must not run
    21  STOP: this run hit max_iterations
    22  STOP: this run hit per_run_limit_tokens
    23  STOP: max_consecutive_failures reached

Anything >= 20 means "stop now and alert"; never retry on it.

Limits live in budget/budget.json. The ledger (budget/ledger.json) is machine
state, written atomically (temp file + os.replace) and owned by this script
alone — one ledger per job, so two jobs never share a writer. The orchestrator
mirrors `status` into STATE.md; nothing else writes the ledger.

This works whether or not your scheduler has its own max_iterations / budget
knobs. If it does, set those too: two independent brakes beat one.
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "budget.json"
DEFAULT_LEDGER = HERE / "ledger.json"

OK, USAGE = 0, 2
STOP_PERIOD, STOP_ITERATIONS, STOP_RUN_TOKENS, STOP_FAILURES = 20, 21, 22, 23
KEEP_RUNS = 30  # the ledger must not grow forever

DEFAULTS = {
    "period": "daily",
    "period_limit_tokens": 200000,
    "per_run_limit_tokens": 50000,
    "max_iterations": 50,
    "max_consecutive_failures": 3,
    "thresholds": {"warning": 0.8, "degraded": 0.9},
    "degrade": {},
}


class BudgetStop(Exception):
    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _now() -> datetime:
    return datetime.now(timezone.utc)


def period_key(period: str, now: datetime) -> str:
    if period == "daily":
        return now.strftime("%Y-%m-%d")
    if period == "weekly":
        y, w, _ = now.isocalendar()
        return f"{y}-W{w:02d}"
    if period == "monthly":
        return now.strftime("%Y-%m")
    raise ValueError(f"unknown period: {period!r} (daily | weekly | monthly)")


def load_config(path: Path) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    if path.exists():
        user = json.loads(path.read_text(encoding="utf-8"))
        for k, v in user.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    for k in ("period_limit_tokens", "per_run_limit_tokens", "max_iterations",
              "max_consecutive_failures"):
        if not isinstance(cfg[k], int) or cfg[k] <= 0:
            raise ValueError(f"budget.json: {k} must be a positive integer, got {cfg[k]!r}")
    period_key(cfg["period"], _now())  # validates the name
    return cfg


def _atomic_write_json(path: Path, data: dict) -> None:
    """temp file in the same directory + os.replace: readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent),
                                      prefix=".ledger_tmp_", suffix=".json", delete=False)
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
        os.replace(tmp.name, path)
    except BaseException:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
        raise


class Guard:
    def __init__(self, config: Path = DEFAULT_CONFIG, ledger: Path = DEFAULT_LEDGER, now=None):
        self.cfg = load_config(Path(config))
        self.ledger_path = Path(ledger)
        self._now = now or _now
        self.ledger = self._load_ledger()

    # -- ledger ------------------------------------------------------------
    def _load_ledger(self) -> dict:
        if self.ledger_path.exists():
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        else:
            data = {}
        data.setdefault("period", "")
        data.setdefault("period_used_tokens", 0)
        data.setdefault("status", "normal")
        data.setdefault("consecutive_failures", 0)
        data.setdefault("runs", {})
        return data

    def _roll_period(self) -> None:
        key = period_key(self.cfg["period"], self._now())
        if self.ledger["period"] != key:
            # A new budget period resets usage and lifts a circuit break.
            # Consecutive failures are NOT reset: a job that kept failing
            # yesterday should not get a fresh streak at midnight.
            self.ledger["period"] = key
            self.ledger["period_used_tokens"] = 0
            self.ledger["status"] = "normal"

    def _status_for(self, used: int) -> str:
        limit = self.cfg["period_limit_tokens"]
        t = self.cfg["thresholds"]
        if used >= limit:
            return "circuit_broken"
        if used >= limit * t["degraded"]:
            return "degraded"
        if used >= limit * t["warning"]:
            return "warning"
        return "normal"

    def save(self) -> None:
        runs = self.ledger["runs"]
        if len(runs) > KEEP_RUNS:
            for rid in sorted(runs, key=lambda r: runs[r].get("started", ""))[:-KEEP_RUNS]:
                del runs[rid]
        self.ledger["updated"] = self._now().isoformat(timespec="seconds")
        _atomic_write_json(self.ledger_path, self.ledger)

    def report(self) -> dict:
        out = {
            "status": self.ledger["status"],
            "period": self.ledger["period"],
            "period_used_tokens": self.ledger["period_used_tokens"],
            "period_limit_tokens": self.cfg["period_limit_tokens"],
            "consecutive_failures": self.ledger["consecutive_failures"],
        }
        if out["status"] == "degraded":
            out["degrade"] = self.cfg.get("degrade") or {}
        return out

    # -- commands ----------------------------------------------------------
    def preflight(self, run_id: str) -> dict:
        self._roll_period()
        if self.ledger["status"] == "circuit_broken":
            self.save()
            raise BudgetStop(STOP_PERIOD, "period budget exhausted (circuit_broken); "
                                          "wait for the next period or raise period_limit_tokens")
        if self.ledger["consecutive_failures"] >= self.cfg["max_consecutive_failures"]:
            self.save()
            raise BudgetStop(STOP_FAILURES, f"{self.ledger['consecutive_failures']} consecutive "
                                            "failures; a human must reset before the next run")
        self.ledger["runs"].setdefault(run_id, {
            "started": self._now().isoformat(timespec="seconds"),
            "iterations": 0,
            "tokens": 0,
        })
        self.save()
        return self.report()

    def tick(self, run_id: str, tokens: int = 0, failed: bool = False) -> dict:
        if tokens < 0:
            raise ValueError("--tokens must be >= 0")
        run = self.ledger["runs"].get(run_id)
        if run is None:
            raise ValueError(f"unknown run {run_id!r}: call preflight first")
        self._roll_period()
        run["iterations"] += 1
        run["tokens"] += tokens
        self.ledger["period_used_tokens"] += tokens
        self.ledger["consecutive_failures"] = (
            self.ledger["consecutive_failures"] + 1 if failed else 0)
        self.ledger["status"] = self._status_for(self.ledger["period_used_tokens"])
        self.save()

        # Order matters: the period budget is the hardest limit.
        if self.ledger["status"] == "circuit_broken":
            raise BudgetStop(STOP_PERIOD, "period budget exhausted during this run")
        if run["tokens"] >= self.cfg["per_run_limit_tokens"]:
            raise BudgetStop(STOP_RUN_TOKENS, f"run used {run['tokens']} tokens "
                                              f"(limit {self.cfg['per_run_limit_tokens']})")
        if run["iterations"] >= self.cfg["max_iterations"]:
            raise BudgetStop(STOP_ITERATIONS, f"run reached {run['iterations']} iterations "
                                              f"(limit {self.cfg['max_iterations']})")
        if self.ledger["consecutive_failures"] >= self.cfg["max_consecutive_failures"]:
            raise BudgetStop(STOP_FAILURES, f"{self.ledger['consecutive_failures']} consecutive failures")
        return self.report()

    def reset_failures(self) -> dict:
        """Human-only: acknowledge a failure streak so the job may run again."""
        self.ledger["consecutive_failures"] = 0
        self.save()
        return self.report()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cron budget guardrail (exit >= 20 means stop).")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--run-id", required=True)
    p = sub.add_parser("tick")
    p.add_argument("--run-id", required=True)
    p.add_argument("--tokens", type=int, default=0)
    p.add_argument("--failed", action="store_true", help="this step failed")
    sub.add_parser("status")
    sub.add_parser("reset-failures", help="human acknowledgement of a failure streak")
    args = ap.parse_args(argv)

    try:
        g = Guard(Path(args.config), Path(args.ledger))
        if args.cmd == "preflight":
            out = g.preflight(args.run_id)
        elif args.cmd == "tick":
            out = g.tick(args.run_id, args.tokens, args.failed)
        elif args.cmd == "reset-failures":
            out = g.reset_failures()
        else:
            out = g.report()
    except BudgetStop as e:
        print(json.dumps({"stop": True, "code": e.code, "reason": e.reason}, ensure_ascii=False))
        return e.code
    except (ValueError, json.JSONDecodeError, OSError) as e:
        print(f"budget_guard: {e}", file=sys.stderr)
        return USAGE
    print(json.dumps(out, ensure_ascii=False))
    return OK


if __name__ == "__main__":
    sys.exit(main())
