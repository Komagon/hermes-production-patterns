"""hpp audit (scoring model v2): evidence is structure, not vocabulary.

Two regressions are guarded here:

  * v1.x — 13 zero-byte files named monitor.md / STATE.md / checker.md scored
    86/100 "Production Ready";
  * v2.5 — a one-line README saying 「本项目暂无 idempotency、没有 monitor、
    无 checkpoint……」 scored 100/100, because a check passed whenever its
    keyword appeared anywhere, including in a sentence denying it.

Every check now parses an artifact. The fixtures below are therefore small but
*real* projects; prose of any kind must earn nothing.
"""

import json

GOOD = {
    "STATE.md": (
        "# STATE: news-digest\n\n"
        "## Current Run\n"
        "- **Last run**: 2026-11-30T09:00:00+08:00\n"
        "- **Status**: idle\n"
        "- **Current batch**: 2026-11-30\n\n"
        "## Progress\n\n| Metric | Value |\n|:---|:---|\n| processed | 12 |\n\n"
        "## Idempotency Keys\n- 2026-11-29: fetch: batch-001\n- 2026-11-30: fetch: batch-002\n\n"
        "## Lessons Learned\n- 2026-11-29: source A rate-limits at 10 req/min\n"
    ),
    "job.py": (
        "import shutil\nfrom pathlib import Path\n\nCHECKPOINT_EVERY = 5\n\n\n"
        "def already_done(state_text, key):\n"
        "    return key in state_text.split('## Idempotency Keys', 1)[-1]\n\n\n"
        "def run(state_path, key, items, notify):\n"
        "    state = Path(state_path)\n"
        "    if already_done(state.read_text(encoding='utf-8'), key):\n"
        "        return 'skipped'\n"
        "    shutil.copy(state, str(state) + '.snapshot')\n"
        "    try:\n"
        "        for i, _ in enumerate(items):\n"
        "            if i % CHECKPOINT_EVERY == 0:\n"
        "                state.with_suffix('.ckpt').write_text(str(i), encoding='utf-8')\n"
        "    except Exception as e:\n"
        "        notify(f'job failed: {e}')\n"
        "        raise\n"
        "    return 'done'\n"
    ),
    "tests/test_job.py": (
        "import job\n\n\n"
        "def test_idempotent_rerun_is_skipped(tmp_path):\n"
        "    s = tmp_path / 'STATE.md'\n"
        "    s.write_text('## Idempotency Keys\\n- 2026-11-30: fetch: k1\\n', encoding='utf-8')\n"
        "    assert job.run(s, 'k1', [], print) == 'skipped'\n\n\n"
        "def test_resume_from_checkpoint(tmp_path):\n"
        "    s = tmp_path / 'STATE.md'\n"
        "    s.write_text('## Idempotency Keys\\n', encoding='utf-8')\n"
        "    assert job.run(s, 'k2', range(6), print) == 'done'\n"
    ),
    "config.yaml": "job:\n  monitor:\n    alert_on_failure: true\n    alert_channel: telegram\n",
    "monitor/runs.log": (
        "# ts | status | batch | duration_s | note\n"
        "2026-11-28T09:00:00+08:00 | ok | 001 | 41 | -\n"
        "2026-11-29T09:00:00+08:00 | failed | 002 | 12 | timeout\n"
        "2026-11-30T09:00:00+08:00 | ok | 002 | 44 | retried\n"
    ),
    "METRICS.md": (
        "| 指标 | 定义 | 当前值 |\n|:--|:--|:--|\n"
        "| 成功率 | PASS/总数 | 96% |\n| 重试率 | 重试占比 | 4% |\n| 平均耗时 | 分钟 | 7.5 |\n"
    ),
    "ROLLBACK.md": "# 回滚\n\n1. 暂停 cron\n2. 用 STATE.md.snapshot 覆盖 STATE.md\n3. 重跑上一个通过的版本\n",
    "schemas/output.schema.json": json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object", "properties": {"title": {"type": "string"}},
    }),
    "checker/PROMPT.md": "你是 Checker。先按 schemas/output.schema.json 校验字段,再逐条对照 red-flags.md,只输出 PASS / FAIL 与定位。\n",
    "maker/PROMPT.md": "你是 Maker。根据当日抓取的条目生成摘要,每条事实附来源链接,输出符合 output schema 的 JSON。\n",
    "checker/red-flags.md": "- 缺少 schema 必填字段\n- 事实没有来源链接\n- 摘要超过 300 字\n",
    "regression/regression.json": json.dumps(
        {"cases": [{"prompt": f"case {i}", "assertions": ["PASS"]} for i in range(3)]}),
    "BASELINE.md": "# Baseline v1.2\n\n2026-11-30 v1.2 : success=96% retry=4% latency=7.5min\n",
    "GATE.md": "| 日期 | 改动 | 判定 |\n|--|--|--|\n| 2026-11-20 | 摘要长度上限 300 | PASS → Deploy |\n",
}

NEGATION_README = (
    "本项目暂无 idempotency、没有 monitor/alert、没有 runs.log、不处理 error、无 metrics、"
    "无 STATE.md、无 checkpoint、无 rollback、无 schema.json、无 checker、无 red-flags、"
    "无 regression.json、无 BASELINE、无 gate。"
)


def _json(out):
    return json.loads(out[out.index("{"):])


def _audit(run_cli, proj):
    code, out = run_cli("audit", proj, "--json")
    assert code == 0, out
    return _json(out)


def _levels(payload):
    return {c["id"]: c["level"] for c in payload["checks"]}


# ---------------------------------------------------------------------------
# prose earns nothing
# ---------------------------------------------------------------------------

def test_empty_files_score_zero(run_cli, make_project):
    names = [
        "monitor.md", "alert.md", "STATE.md", "schema.json", "checker.md",
        "red-flags.md", "regression.json", "BASELINE.md", "GATE.md",
        "METRICS.md", "idempotency.txt", "runs.log",
    ]
    proj = make_project({n: "" for n in names}, name="hollow")
    assert _audit(run_cli, proj)["score"] == 0


def test_a_readme_denying_every_pattern_scores_zero(run_cli, make_project):
    """The v2.5 hole: this README scored 100/100 Production Ready."""
    proj = make_project({"README.md": NEGATION_README}, name="denial")
    payload = _audit(run_cli, proj)
    assert payload["score"] == 0
    assert payload["grade"] == "Prototype"


def test_keyword_stuffed_files_stay_prototype(run_cli, make_project):
    words = ("idempotency monitor alert runs.log error recovery METRICS STATE.md "
             "checkpoint rollback schema.json checker red-flags regression.json BASELINE GATE")
    body = f"本文件描述 {words} 的设计,后续补充实现细节。\n" * 3
    names = ["monitor.md", "STATE.md", "checker.md", "red-flags.md", "BASELINE.md",
             "GATE.md", "METRICS.md", "regression.json", "schema.json", "runs.log"]
    proj = make_project({n: body for n in names}, name="stuffed")
    assert _audit(run_cli, proj)["score"] < 15


def test_copying_this_repos_agents_md_earns_nothing(run_cli, make_project, root):
    proj = make_project({"AGENTS.md": (root / "AGENTS.md").read_text(encoding="utf-8")},
                        name="agents-only")
    assert _audit(run_cli, proj)["score"] == 0


# ---------------------------------------------------------------------------
# real artifacts earn points, and the reason is reported
# ---------------------------------------------------------------------------

def test_well_built_project_scores_full_marks(run_cli, make_project):
    payload = _audit(run_cli, make_project(GOOD, name="good"))
    assert payload["score"] == 100, [c for c in payload["checks"] if c["level"] != "full"]
    assert payload["missing"] == [] and payload["partial"] == []
    assert all(c["evidence"] for c in payload["checks"])


def test_prose_does_not_subtract_either(run_cli, make_project):
    """Structure decides; a denying README neither adds nor removes points."""
    proj = make_project(dict(GOOD, **{"README.md": NEGATION_README}), name="good-readme")
    assert _audit(run_cli, proj)["score"] == 100


def test_vacuous_test_is_only_partial(run_cli, make_project):
    """A test that never imports project code proves nothing about it.

    starter-kits/cron-production/tests/test_idempotency.py was exactly this:
    it appended a key to a dict it had just built and asserted it was there.
    """
    files = dict(GOOD)
    files["tests/test_job.py"] = files["tests/test_job.py"].replace("import job\n", "")
    levels = _levels(_audit(run_cli, make_project(files, name="vacuous")))
    assert levels["A2"] == "partial"
    assert levels["C2"] == "partial"


def test_template_state_is_only_partial(run_cli, make_project):
    files = dict(GOOD)
    files["STATE.md"] = files["STATE.md"].replace(
        "2026-11-30T09:00:00+08:00", "{ISO timestamp}")
    assert _levels(_audit(run_cli, make_project(files, name="tmpl")))["C1"] == "partial"


def test_unmeasured_metrics_are_only_partial(run_cli, make_project):
    files = dict(GOOD)
    files["METRICS.md"] = (
        "| 指标 | 定义 | 当前值 |\n|:--|:--|:--|\n"
        "| 成功率 | PASS/总数 | (填) |\n| 重试率 | 重试占比 | (填) |\n| 耗时 | 分钟 | (填) |\n"
    )
    assert _levels(_audit(run_cli, make_project(files, name="unmeasured")))["B3"] == "partial"


def test_unreferenced_schema_is_only_partial(run_cli, make_project):
    files = dict(GOOD)
    files["checker/PROMPT.md"] = "你是 Checker。逐条对照 red-flags.md,只输出 PASS / FAIL 与定位,不复述全文。\n"
    assert _levels(_audit(run_cli, make_project(files, name="unwired")))["D1"] == "partial"


def test_partial_is_worth_half(run_cli, make_project):
    """audit/scoring/readiness-score.md rule 1, which v1 never implemented."""
    files = dict(GOOD)
    files["METRICS.md"] = "| 指标 | 定义 | 当前值 |\n|:--|:--|:--|\n| 成功率 | PASS/总数 | (填) |\n"
    payload = _audit(run_cli, make_project(files, name="half"))
    b3 = next(c for c in payload["checks"] if c["id"] == "B3")
    assert b3["level"] == "partial"
    assert b3["awarded"] == b3["points"] / 2


def test_fail_under_controls_exit_code(run_cli, make_project):
    proj = make_project({"x.md": ""}, name="gate")
    assert run_cli("audit", proj)[0] == 0
    assert run_cli("audit", proj, "--fail-under", "85")[0] == 1


def test_scaffolded_kit_is_not_instantly_production_ready(run_cli, tmp_path):
    dest = tmp_path / "kit"
    assert run_cli("init", "basic-agent", dest)[0] == 0
    score = _audit(run_cli, dest)["score"]
    assert score < 60, "a fresh scaffold is a template, not evidence"


def test_verbose_output_marks_partial_checks(run_cli, make_project):
    files = dict(GOOD)
    del files["GATE.md"]
    files["evolution-gate/GATE.md"] = "| 闸门 | 通过条件 | 判定 |\n|--|--|--|\n| G1 | 有 metrics 数据证明问题存在 | ☐ |\n"
    code, out = run_cli("audit", make_project(files, name="verbose"), "-v")
    assert code == 0
    assert "◐ E3" in out
    assert "Partial evidence" in out
