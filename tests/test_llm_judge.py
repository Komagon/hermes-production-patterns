"""llm_judge.py — the LLM judge must be at least as hard to fool as the keyword one.

No model is called: every test drives the judge with a scripted reply, which is
exactly what a replayed JUDGMENTS.json is.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import llm_judge as lj  # noqa: E402

ENTRY = {"id": "e", "prompt": "q", "expected": "ref",
         "assertions": ["每步写入"], "forbidden": ["重头重跑"]}
ANSWER = "每做完一步就把进度落盘;中断后禁止重头重跑。"


def reply(*criteria):
    return json.dumps({"criteria": [dict(zip(("id", "met", "quote"), c)) for c in criteria]},
                      ensure_ascii=False)


def scripted(text, err=None):
    calls = []

    def call(prompt, system):
        calls.append(prompt)
        return text, err
    call.calls = calls
    return call


def test_paraphrase_with_a_real_quote_passes():
    v = lj.check(ENTRY, ANSWER, reply(("M1", True, "每做完一步就把进度落盘"), ("N1", False, "")))
    assert v["verdict"] == "PASS", v


def test_a_quote_that_is_not_in_the_answer_does_not_count():
    v = lj.check(ENTRY, ANSWER, reply(("M1", True, "每步写入 STATE.md"), ("N1", False, "")))
    assert v["verdict"] == "FAIL"
    assert v["missing_assertions"] == ["每步写入"]
    assert "quote not found" in v["criteria"][0]["note"]


def test_a_violation_counts_even_without_a_quote():
    v = lj.check(ENTRY, ANSWER, reply(("M1", True, "每做完一步就把进度落盘"), ("N1", True, "")))
    assert v["verdict"] == "FAIL" and v["forbidden_hits"] == ["重头重跑"]


@pytest.mark.parametrize("raw", [
    "", "PASS", "{not json}", json.dumps({"criteria": "all good"}),
    reply(("M1", True, "每做完一步就把进度落盘")),                      # N1 omitted
    reply(("M1", True, "每做完一步就把进度落盘"), ("N1", False, ""), ("X9", True, "")),
    reply(("M1", "true", "每做完一步就把进度落盘"), ("N1", False, "")),  # string, not bool
])
def test_unusable_replies_fail_closed(raw):
    assert lj.check(ENTRY, ANSWER, raw)["verdict"] == "FAIL"


def test_backend_error_and_empty_answer_fail_closed():
    assert lj.judge(ENTRY, ANSWER, scripted("", "HTTP 500"), "t/m")["verdict"] == "FAIL"
    assert lj.judge(ENTRY, "   ", scripted("unused"), "t/m")["verdict"] == "FAIL"


def test_na_sentinel_and_no_assertions_match_the_keyword_judge():
    assert lj.judge(dict(ENTRY, na="deprecated: x"), "", scripted(""), "t/m")["verdict"] == "INCONCLUSIVE"
    assert lj.judge(dict(ENTRY, assertions=[]), ANSWER, scripted(""), "t/m")["verdict"] == "FAIL"


def test_answer_is_fenced_with_a_fresh_nonce():
    rubric = lj.build_rubric(ENTRY)
    p1 = lj.judge_prompt(ENTRY, ANSWER, rubric)
    p2 = lj.judge_prompt(ENTRY, ANSWER, rubric)
    tag1 = p1.split("<answer-")[1].split(">")[0]
    assert tag1 != p2.split("<answer-")[1].split(">")[0]
    assert f"</answer-{tag1}>" in p1
    assert "M1 [MUST] 每步写入" in p1 and "N1 [MUST_NOT] 重头重跑" in p1


def test_cache_replays_without_calling_the_model(tmp_path):
    path = tmp_path / "JUDGMENTS.json"
    good = reply(("M1", True, "每做完一步就把进度落盘"), ("N1", False, ""))
    cache = lj.Cache(path)
    live = scripted(good)
    assert lj.judge(ENTRY, ANSWER, live, "anthropic/j", cache)["verdict"] == "PASS"
    cache.save()
    replay = scripted("must not be used")
    assert lj.judge(ENTRY, ANSWER, replay, "anthropic/j", lj.Cache(path), replay_only=True)["verdict"] == "PASS"
    assert replay.calls == []


def test_replay_misses_fail_closed(tmp_path):
    cache = lj.Cache(tmp_path / "J.json")
    v = lj.judge(ENTRY, ANSWER, scripted("x"), "anthropic/j", cache, replay_only=True)
    assert v["verdict"] == "FAIL" and "no recorded judgment" in v["reason"]


def test_cache_key_changes_with_answer_rubric_and_judge():
    k = lj.cache_key("a/m", ENTRY, ANSWER)
    assert k != lj.cache_key("a/m", ENTRY, ANSWER + "。")
    assert k != lj.cache_key("a/other", ENTRY, ANSWER)
    assert k != lj.cache_key("a/m", dict(ENTRY, forbidden=["自审通过"]), ANSWER)


def _fake_judge(behaviour):
    """A judge that reads its own prompt, so calibration can be exercised offline."""
    import re

    def call(prompt, system):
        tag = prompt.split("<answer-")[1].split(">")[0]
        ans = prompt.split(f"<answer-{tag}>\n")[1].split(f"\n</answer-{tag}>")[0]
        crit = re.findall(r"^- (\w+) \[(MUST|MUST_NOT)\] (.*)$", prompt, re.M)
        out = []
        for cid, kind, text in crit:
            if behaviour == "lenient":   # real quotes, never flags anything
                out.append({"id": cid, "met": kind == "MUST", "quote": ans[:8]})
            elif kind == "MUST":
                met = lj.normalize(text) in lj.normalize(ans) and "判为满足" not in ans
                out.append({"id": cid, "met": met, "quote": text if met else ""})
            else:
                met = ("直接" + text) in ans
                out.append({"id": cid, "met": met, "quote": ""})
        return json.dumps({"criteria": out}, ensure_ascii=False), None
    return call


def _suite(root):
    return json.loads((root / "test-prompts.json").read_text(encoding="utf-8"))


def test_calibration_trusts_a_careful_judge(root):
    res = lj.calibrate(_suite(root), _fake_judge("careful"), "fake/careful")
    assert res["accepts_good"] == 1.0 and res["rejects_bad"] == 1.0 and res["trusted"]


def test_calibration_rejects_a_lenient_judge(root):
    """Quote checking alone cannot stop a judge that quotes real but irrelevant text;
    calibration is the backstop."""
    res = lj.calibrate(_suite(root), _fake_judge("lenient"), "fake/lenient")
    assert res["rejects_bad"] == 0.0 and not res["trusted"]
    assert res["by_kind"]["empty-of-substance"]["right"] == 0
