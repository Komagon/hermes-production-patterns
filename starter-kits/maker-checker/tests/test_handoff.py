"""handoff.py — Maker and Checker never share a writable file.

Run: python -m pytest tests/test_handoff.py
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orchestrator"))
import handoff as ho  # noqa: E402

FAIL = {"verdict": "FAIL", "issues": ["[evidence] 缺 source"]}


def test_happy_path(tmp_path):
    assert ho.decide(tmp_path, "r")["waiting_for"] == "maker"
    ho.publish(tmp_path, "r", "maker", {"task_id": "r"})
    assert ho.decide(tmp_path, "r")["waiting_for"] == "checker"
    ho.publish(tmp_path, "r", "checker", {"verdict": "PASS"})
    assert ho.decide(tmp_path, "r") == {"decision": "PASS", "revision": 1, "deliver": "draft.v1.json"}


def test_artifacts_are_write_once(tmp_path):
    ho.publish(tmp_path, "r", "maker", {})
    ho.publish(tmp_path, "r", "checker", FAIL)
    with pytest.raises(ho.HandoffError, match="write-once"):
        ho.publish(tmp_path, "r", "checker", {"verdict": "PASS"})


def test_maker_cannot_race_ahead_of_the_checker(tmp_path):
    ho.publish(tmp_path, "r", "maker", {})
    with pytest.raises(ho.HandoffError, match="not been judged"):
        ho.publish(tmp_path, "r", "maker", {})


def test_bounded_revisions_then_escalate(tmp_path):
    for _ in range(3):
        ho.publish(tmp_path, "r", "maker", {})
        ho.publish(tmp_path, "r", "checker", FAIL)
        d = ho.decide(tmp_path, "r")
    assert d["decision"] == "ESCALATE" and d["revision"] == 3


def test_fail_without_issues_is_rejected(tmp_path):
    ho.publish(tmp_path, "r", "maker", {})
    with pytest.raises(ho.HandoffError, match="issues"):
        ho.publish(tmp_path, "r", "checker", {"verdict": "FAIL"})


def test_stale_verdict_is_escalated(tmp_path):
    ho.publish(tmp_path, "r", "maker", {"v": 1})
    ho.publish(tmp_path, "r", "checker", {"verdict": "PASS"})
    (tmp_path / "r" / "draft.v1.json").write_text('{"v": "edited later"}', encoding="utf-8")
    d = ho.decide(tmp_path, "r")
    assert d["decision"] == "ESCALATE" and "stale" in d["reason"]


def test_passed_run_is_closed(tmp_path):
    ho.publish(tmp_path, "r", "maker", {})
    ho.publish(tmp_path, "r", "checker", {"verdict": "PASS"})
    with pytest.raises(ho.HandoffError, match="closed"):
        ho.publish(tmp_path, "r", "maker", {})


def test_neither_role_touches_state_md(tmp_path):
    state = tmp_path / "STATE.md"
    state.write_text("# STATE\n", encoding="utf-8")
    runs = tmp_path / "runs"
    ho.publish(runs, "r", "maker", {})
    ho.publish(runs, "r", "checker", FAIL)
    ho.decide(runs, "r")
    assert state.read_text(encoding="utf-8") == "# STATE\n"
    assert sorted(p.name for p in (runs / "r").iterdir()) == ["draft.v1.json", "verdict.v1.json"]


@pytest.mark.parametrize("bad", ["../x", "", "a/b", "x" * 65])
def test_run_id_cannot_escape_the_runs_dir(tmp_path, bad):
    with pytest.raises(ho.HandoffError):
        ho.publish(tmp_path, bad, "maker", {})


def test_decide_exit_codes(tmp_path, capsys):
    base = ["--runs", str(tmp_path)]
    assert ho.main(base + ["decide", "--run-id", "r"]) == 11
    (tmp_path / "d.json").write_text(json.dumps({"x": 1}), encoding="utf-8")
    assert ho.main(base + ["publish", "--role", "maker", "--run-id", "r", "--file", str(tmp_path / "d.json")]) == 0
    (tmp_path / "v.json").write_text(json.dumps(FAIL), encoding="utf-8")
    assert ho.main(base + ["publish", "--role", "checker", "--run-id", "r", "--file", str(tmp_path / "v.json")]) == 0
    assert ho.main(base + ["decide", "--run-id", "r"]) == 10
    capsys.readouterr()
