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
