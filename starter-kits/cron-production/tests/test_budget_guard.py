"""budget_guard.py — every limit is enforced by exit code, not by the prompt.

Run: python -m pytest tests/test_budget_guard.py
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "budget"))
import budget_guard as bg  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "budget.json"
    p.write_text(json.dumps({
        "period_limit_tokens": 1000,
        "per_run_limit_tokens": 600,
        "max_iterations": 5,
        "max_consecutive_failures": 3,
        "degrade": {"model": "small"},
    }), encoding="utf-8")
    return p


@pytest.fixture
def clock():
    t = [datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)]
    return t


def guard(cfg, tmp_path, clock):
    return bg.Guard(cfg, tmp_path / "ledger.json", now=lambda: clock[0])


def test_shipped_config_is_valid():
    cfg = bg.load_config(Path(__file__).resolve().parents[1] / "budget" / "budget.json")
    assert cfg["max_iterations"] > 0 and cfg["per_run_limit_tokens"] > 0


def test_max_iterations_stops_the_run(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("r1")
    for _ in range(4):
        g.tick("r1", 10)
    with pytest.raises(bg.BudgetStop) as e:
        g.tick("r1", 10)
    assert e.value.code == bg.STOP_ITERATIONS


def test_per_run_token_cap(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("r1")
    with pytest.raises(bg.BudgetStop) as e:
        g.tick("r1", 650)
    assert e.value.code == bg.STOP_RUN_TOKENS


def test_thresholds_warn_then_degrade_then_break(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("a")
    assert g.tick("a", 500)["status"] == "normal"
    g.preflight("b")
    assert g.tick("b", 300)["status"] == "warning"
    out = g.tick("b", 150)
    assert out["status"] == "degraded" and out["degrade"] == {"model": "small"}
    with pytest.raises(bg.BudgetStop) as e:
        g.tick("b", 100)
    assert e.value.code == bg.STOP_PERIOD


def test_circuit_break_blocks_the_next_run_until_the_period_rolls(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("a")
    with pytest.raises(bg.BudgetStop):
        g.tick("a", 1000)
    with pytest.raises(bg.BudgetStop) as e:
        guard(cfg, tmp_path, clock).preflight("b")   # fresh process, same ledger
    assert e.value.code == bg.STOP_PERIOD
    clock[0] += timedelta(days=1)
    assert guard(cfg, tmp_path, clock).preflight("c")["status"] == "normal"


def test_failure_streak_survives_restarts_and_needs_a_human(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("f")
    g.tick("f", 1, failed=True)
    g.tick("f", 1, failed=True)
    with pytest.raises(bg.BudgetStop) as e:
        g.tick("f", 1, failed=True)
    assert e.value.code == bg.STOP_FAILURES
    clock[0] += timedelta(days=1)  # a new period must NOT reset the streak
    with pytest.raises(bg.BudgetStop):
        guard(cfg, tmp_path, clock).preflight("g")
    guard(cfg, tmp_path, clock).reset_failures()
    assert guard(cfg, tmp_path, clock).preflight("g")["status"] == "normal"


def test_a_success_resets_the_streak(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    g.preflight("f")
    g.tick("f", 1, failed=True)
    g.tick("f", 1, failed=True)
    assert g.tick("f", 1)["consecutive_failures"] == 0


def test_tick_without_preflight_is_an_error(cfg, tmp_path, clock):
    with pytest.raises(ValueError):
        guard(cfg, tmp_path, clock).tick("ghost", 1)


def test_cli_exit_codes(cfg, tmp_path, capsys):
    led = tmp_path / "ledger.json"
    base = ["--config", str(cfg), "--ledger", str(led)]
    assert bg.main(base + ["preflight", "--run-id", "r"]) == 0
    assert bg.main(base + ["tick", "--run-id", "r", "--tokens", "999"]) == bg.STOP_RUN_TOKENS
    assert bg.main(base + ["tick", "--run-id", "nope"]) == bg.USAGE
    capsys.readouterr()


def test_ledger_is_bounded(cfg, tmp_path, clock):
    g = guard(cfg, tmp_path, clock)
    for i in range(bg.KEEP_RUNS + 10):
        clock[0] += timedelta(seconds=1)
        g.preflight(f"r{i}")
    data = json.loads((tmp_path / "ledger.json").read_text(encoding="utf-8"))
    assert len(data["runs"]) == bg.KEEP_RUNS
    assert "r0" not in data["runs"]
