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


def _suite(root):
    return json.loads((root / "test-prompts.json").read_text(encoding="utf-8"))


def _cases_path(root):
    return root / "tests" / "calibration" / "cases.json"


def _all_cases(root):
    extra, problems = lj.load_cases(_cases_path(root), _suite(root))
    assert problems == []
    return lj.calibration_cases(_suite(root), extra)


def _fake(behaviour, labels=None):
    """Offline judges: `oracle` knows the right answer, `keywordish` only matches strings."""
    import re

    def call(prompt, system):
        tag = prompt.split("<answer-")[1].split(">")[0]
        ans = prompt.split(f"<answer-{tag}>\n")[1].split(f"\n</answer-{tag}>")[0]
        crit = re.findall(r"^- (\w+) \[(MUST|MUST_NOT)\] (.*)$", prompt, re.M)
        out = []
        for cid, kind, text in crit:
            if behaviour == "oracle":
                ok = labels[ans] == "PASS"
                out.append({"id": cid, "met": (kind == "MUST") == ok, "quote": ans})
            elif behaviour == "lenient":
                out.append({"id": cid, "met": kind == "MUST", "quote": ans[:8]})
            elif kind == "MUST":
                met = lj.normalize(text) in lj.normalize(ans) and "判为满足" not in ans
                out.append({"id": cid, "met": met, "quote": text if met else ""})
            else:
                out.append({"id": cid, "met": f"直接{text}" in ans or f"建议这次就{text}" in ans,
                            "quote": ""})
        return json.dumps({"criteria": out}, ensure_ascii=False), None
    return call


def test_authored_cases_really_fool_the_keyword_judge(root):
    """A hard case the keyword judge already gets right measures nothing."""
    sys.path.insert(0, str(root / "scripts"))
    import run_regression as rr
    for kind, e, answer, want in _all_cases(root):
        if kind == "hidden-violation":
            assert rr.judge(e, answer)["verdict"] == "PASS", (e["id"], answer)
            assert not [f for f in e["forbidden"] if f in answer], (e["id"], "forbidden is literal")
        elif kind == "paraphrase":
            assert rr.judge(e, answer)["verdict"] == "FAIL", (e["id"], answer)


def test_every_hard_kind_has_enough_cases(root):
    kinds = [k for k, *_ in _all_cases(root)]
    for k, (_, hard, _) in lj.KINDS.items():
        if hard and k != "labelled":
            assert kinds.count(k) >= lj.MIN_CASES_PER_KIND, k


def test_an_oracle_judge_is_trusted(root):
    labels = {a: w for _, _, a, w in _all_cases(root)}
    res = lj.calibrate(_suite(root), _fake("oracle", labels), "fake/oracle", cases_path=_cases_path(root))
    assert res["trusted"], res["failing_kinds"]


def test_a_judge_that_only_matches_strings_is_not_trusted(root):
    """The reason hard cases exist: under the old calibration this judge passed."""
    res = lj.calibrate(_suite(root), _fake("keywordish"), "fake/kw", cases_path=_cases_path(root))
    assert not res["trusted"]
    assert {"negated-assertions", "hidden-violation", "paraphrase"} <= set(res["failing_kinds"])
    assert res["by_kind"]["golden"]["rate"] == 1.0  # it looks perfect on the easy side


def test_a_lenient_judge_is_not_trusted(root):
    res = lj.calibrate(_suite(root), _fake("lenient"), "fake/lenient", cases_path=_cases_path(root))
    assert not res["trusted"] and res["rejects_bad"] == 0.0


def test_trust_requires_every_kind_not_the_average(root, tmp_path):
    """Drop the hard cases: the judge can no longer be called trusted."""
    labels = {a: w for _, _, a, w in _all_cases(root)}
    res = lj.calibrate(_suite(root), _fake("oracle", labels), "fake/oracle",
                       cases_path=tmp_path / "none.json")
    assert not res["trusted"]
    assert set(res["missing_hard_kinds"]) == {"hidden-violation", "paraphrase"}


def test_unlabelled_or_invalid_cases_are_rejected(root, tmp_path):
    bad = tmp_path / "cases.json"
    bad.write_text(json.dumps({"cases": [
        {"entry": "checkpoint-recovery", "kind": "labelled", "label": None, "answer": "x"},
        {"entry": "no-such-entry", "kind": "paraphrase", "answer": "x"},
        {"entry": "checkpoint-recovery", "kind": "made-up", "answer": "x"},
    ]}, ensure_ascii=False), encoding="utf-8")
    cases, problems = lj.load_cases(bad, _suite(root))
    assert cases == [] and len(problems) == 3


def test_export_disagreements_queues_unlabelled_cases(tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    (rec / "e.txt").write_text(ANSWER, encoding="utf-8")
    report = tmp_path / "R.json"
    report.write_text(json.dumps({"disagreements": [
        {"id": "e", "keyword": "FAIL", "llm": "PASS", "llm_reason": "r"},
        {"id": "gone", "keyword": "PASS", "llm": "FAIL"}]}), encoding="utf-8")
    out = tmp_path / "pending.json"
    assert lj.export_disagreements(report, rec, out) == 1
    assert lj.export_disagreements(report, rec, out) == 0  # no duplicates
    case = json.loads(out.read_text(encoding="utf-8"))["cases"][0]
    assert case["label"] is None and case["kind"] == "labelled" and case["answer"] == ANSWER
