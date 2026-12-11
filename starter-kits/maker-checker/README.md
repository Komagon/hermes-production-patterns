# Maker/Checker Pipeline Starter Kit

> 生成与验证分离的双角色流水线:Maker 产出,Checker 独立验证,失败走压缩反馈与重试。
> 适合:内容生产 / 代码生成 / 研究报告 / 任何失败代价高的任务。

## Patterns Used

| Pattern | 文件 | 作用 |
|:---|:---|:---|
| Maker/Checker | `maker/PROMPT.md` + `checker/PROMPT.md` | 生成与验证必须是两个独立 Agent 实例 |
| Output Schema | `schemas/output.schema.json` | Checker 用 schema 判定,不凭感觉 |
| Red Flags | `checker/red-flags.md` | 硬性一票否决线,违反即 FAIL |
| Error Compact | `checker/feedback.template.md` | FAIL 反馈压缩成结构化摘要,不污染 Maker 上下文 |
| Regression | `regression/regression.json` | 每次改动跑反测集,旧失败不再出现 + 旧成功仍成立 |
| Single Writer | `orchestrator/handoff.py` | 每个文件只有一个写者且只写一次;Maker/Checker 不碰 STATE.md |

## 目录结构

```text
maker-checker/
├── maker/PROMPT.md          # Maker 角色提示词
├── checker/PROMPT.md        # Checker 角色提示词(独立实例)
├── checker/red-flags.md     # 一票否决红线清单
├── checker/feedback.template.md  # FAIL 反馈模板(结构化)
├── schemas/output.schema.json    # 产出契约
├── regression/regression.json    # 反测集(新增条目规则见内注释)
├── orchestrator/handoff.py       # 交接:write-once 发布 + decide(唯一读写 STATE.md 的是 orchestrator)
├── tests/test_handoff.py
├── runs/<run_id>/                # 运行时生成,不进版本库
│   ├── draft.v1.json             #   Maker 写,只写一次
│   └── verdict.v1.json           #   Checker 写,只写一次,记录所判 draft 的 sha256
└── README.md
```

## 安装

```bash
cp -r starter-kits/maker-checker ~/my-mc-pipeline
cd ~/my-mc-pipeline
# 1. 把 maker/PROMPT.md 里的任务描述换成你的真实任务
# 2. 按产出物字段调整 schemas/output.schema.json
# 3. 按业务红线补充 checker/red-flags.md
```

## 流程

```text
Maker(独立实例) 产出
        ↓
Checker(另一个独立实例) 对照 schema + red-flags 判定
        ↓
PASS → 交付 / Publish
FAIL → feedback.template.md 压缩反馈 → Maker 修订(有界重试)
超限 → 升级人工
```

## 谁写什么(单写者)

| 文件 | 唯一写者 | 其他人 |
|:---|:---|:---|
| `runs/<run>/draft.vN.json` | Maker(`handoff.py publish --role maker`) | Checker 只读 |
| `runs/<run>/verdict.vN.json` | Checker(`handoff.py publish --role checker`) | Maker 只读,作为修订反馈 |
| `STATE.md` | orchestrator(调度脚本/cron 本身) | Maker、Checker 都不读不写 |

为什么不让它们通过 STATE.md 交接:两个 Agent 对同一个文件「先读后写」,迟早互相覆盖——这正是失败复盘 [两个 Agent 互相覆盖 STATE.md](../../examples/failures/concurrent-state-conflict.md)。这里的做法是**去掉共享的可写文件**,而不是给它加锁:

- 产物用独占创建写入,第二次写同名文件直接报错,不会悄悄覆盖;
- verdict 记录它判的那份 draft 的 sha256,draft 事后被改 → `decide` 判 ESCALATE;
- Maker 在当前 draft 被判之前不能发新稿,判 PASS 后整个 run 关闭。

orchestrator 每一步只做一件事:

```bash
python orchestrator/handoff.py decide --run-id $RUN
# 0  PASS     → 交付 deliver 指向的 draft,写 STATE.md
# 10 REVISE   → 把 feedback 指向的 verdict 交给 Maker 修订
# 11 WAIT     → 等 waiting_for 指向的角色发布
# 20 ESCALATE → 升级人工(超过修订上限 / verdict 过期)
```

## 使用

```text
# 会话 1(Maker):加载 maker/PROMPT.md,产出初稿 → handoff.py publish --role maker
# 会话 2(Checker):加载 checker/PROMPT.md,只读最新 draft → handoff.py publish --role checker
# orchestrator:handoff.py decide → 按退出码推进,并且只有它写 STATE.md
# Checker 不看 Maker 的推理过程,只验产出
```

## 验证

- [ ] Maker 与 Checker 在两个独立会话/实例中运行
- [ ] Checker 判定有 schema 依据,结论可复现
- [ ] FAIL 反馈是压缩摘要,不是全文粘贴
- [ ] 重试有上限,超限升级人工而非无限循环
- [ ] 改动 prompt 后跑 regression/regression.json,旧行为不回退
- [ ] 跑完一轮,Maker/Checker 的会话日志里没有任何对 STATE.md 的写入
- [ ] `python -m pytest tests/test_handoff.py` 全绿
