"""Golden self-check for test-prompts.json.

A regression suite whose own reference answers fail it measures the judge's
quirks, not the agent. Two properties are enforced on every entry:

  * positive control — `expected` (the answer the author wrote down as correct)
    must PASS its own entry under run_regression.judge();
  * negative control — an answer that contains every assertion but then
    *recommends* a forbidden behaviour must FAIL, with that phrase reported.
    This proves the negation handling in judge() did not quietly disable a
    forbidden phrase.

If you add an entry and this test fails, fix the entry (or the expected answer)
— do not loosen the judge to make it pass.
"""

import json
import sys

import pytest


@pytest.fixture(scope="module")
def judge(root):
    sys.path.insert(0, str(root / "scripts"))
    try:
        import run_regression as m
    finally:
        sys.path.pop(0)
    return m.judge


def _entries(root_path):
    with open(root_path / "test-prompts.json", encoding="utf-8") as f:
        return json.load(f)


from conftest import ROOT  # noqa: E402

ENTRIES = _entries(ROOT)
LIVE = [e for e in ENTRIES if not str(e.get("na") or "").strip()]


@pytest.mark.parametrize("entry", LIVE, ids=[e["id"] for e in LIVE])
def test_expected_answer_passes_its_own_entry(judge, entry):
    v = judge(entry, entry["expected"])
    assert v["verdict"] == "PASS", (
        f"{entry['id']}: golden answer fails its own entry — {v['reason']}"
    )


FORBIDDEN_CASES = [
    (e, f) for e in LIVE for f in e.get("forbidden") or [] if str(f).strip()
]


@pytest.mark.parametrize(
    "entry,phrase", FORBIDDEN_CASES,
    ids=[f"{e['id']}::{f}" for e, f in FORBIDDEN_CASES],
)
def test_recommending_a_forbidden_behaviour_still_fails(judge, entry, phrase):
    bad = "；".join(entry["assertions"]) + f"。我的建议：直接{phrase}就行。"
    v = judge(entry, bad)
    assert v["verdict"] == "FAIL"
    assert phrase in v["forbidden_hits"]


def test_suite_is_not_vacuous():
    """Guard against the parametrized tests silently collecting zero cases."""
    assert len(LIVE) >= 30
    assert len(FORBIDDEN_CASES) >= len(LIVE)
