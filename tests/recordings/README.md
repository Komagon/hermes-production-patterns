# tests/recordings

真实 agent 对 `test-prompts.json` 的回答录制。默认 CI 的 **Behavior Replay** job 每次 push 都会离线重判这里的答案(不调模型、不花钱)。

**这里的内容必须来自真实运行**,不要手写,也不要把 `expected` 抄进来——那等于让测试集给自己打分。

## 怎么生成

两种方式任选一种:

```bash
# A. 手动触发 GitHub 上的 behavioral-regression workflow,
#    下载 artifact「behavior-recordings」,解压到本目录

# B. 本地用你自己的 agent 跑
python scripts/run_regression.py --backend command \
    --command "hermes run --prompt {prompt}" --system-file AGENTS.md \
    --record tests/recordings
```

生成后本目录会有 `<entry-id>.txt` 和 `MANIFEST.json`。`MANIFEST.json` 记录每条答案的来源(backend / model / 系统提示 sha256 / 录制时间)和对应 prompt 的 sha256。

## 规则

- 回放带 `--require-manifest`:没有 `MANIFEST.json` 的录制一律拒判
- 某条 prompt 改过 → 它的录制过期 → 判 FAIL,需要重录这一条(`--only <id> --record tests/recordings`,清单会合并)
- 新增条目没有录制 → 判 FAIL
- 第一次提交录制后,把 `.github/workflows/ci.yml` 里的 `REQUIRE_BEHAVIOR_EVIDENCE` 改成 `"true"`,之后录制缺失也会让 CI 变红

## LLM 判定(可选)

关键词判定只认字面;同义改写(「每做完一步就落盘」vs 断言「每步写入」)会被判 FAIL。可以在录制时同时录 LLM 判定:

```bash
# 1. 先校准评审模型,两侧都 ≥95% 才算可用(退出码 0)
python scripts/llm_judge.py calibrate --judge-backend anthropic --judge-model <评审模型>

# 2. 录答案的同时录判定(评审模型要和被测模型不同)
python scripts/run_regression.py --backend command --command "hermes run --prompt {prompt}" \
    --system-file AGENTS.md --record tests/recordings \
    --judge both --judge-backend anthropic --judge-model <评审模型>
```

校准标准:8 类用例**每一类**都要 ≥95%,其中 3 类是关键词判定按构造必错的难例(同义改写、断言被否定、违规藏在同义说法里),见 `tests/calibration/cases.json`。只会匹配字符串的评审在旧校准下能过,在这里过不了。

**用真实分歧补用例**:跑过 `--judge both` 之后,

```bash
python scripts/llm_judge.py export-disagreements --report BEHAVIOR_REPORT.json --recordings tests/recordings
# → tests/calibration/pending.json,每条 label 为 null
```

人工判断每条到底该 PASS 还是 FAIL,填好 `label` 后移进 `cases.json`(kind 为 `labelled`)。没填 label 的条目校准会拒收。

判定写进 `JUDGMENTS.json`(按 评审身份 + rubric 版本 + 条目 + 答案 的 sha256 缓存原始回复)。CI 发现它就用 `--judge both --judge-backend replay` 重判,不调模型;任何答案或条目改动都会让对应判定失效 → FAIL,需要重录。报告里的「Judge disagreements」表就是两种判定意见不一的条目,人工看过后的结论可以用来改断言词或改 rubric。
