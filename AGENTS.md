# Hermes Production Patterns

## 项目概述

此仓库包含一套生产级的 Hermes Agent 工程模式、公约和模板。目标是帮助开发者从「手写提示词」进化到「设计自主运行的 Agent 系统」。

> 本文件同时是 `scripts/run_regression.py --system-file AGENTS.md` 的系统提示:改这里会改变行为回归的结果,改完请跑一次回归。

## 先读这里:上下文预算

不要通读仓库。按下面的路由表找到 **1–2 个文件**再读。以下文件很大,**只读需要的部分**:

| 文件 | 大小 | 怎么读 |
|:---|:---|:---|
| `CHANGELOG.md` | ~46KB | 只读最上面一个 `## v` 段;查历史时按版本号搜索 |
| `scripts/build_docs.py` | ~58KB | 只为改站点而读;按函数名搜索:`parse_meta`(frontmatter)、`pattern_card`、`make_home` |
| `cli/hpp.py` | ~42KB | 改审计看 `run_audit` 与 `CHECK_GROUPS`;安装逻辑在 `cli/hpp_install.py` |
| `README.md` / `README.en.md` | ~30KB | 写给人看的;Agent 用本文件即可 |
| `conventions/hermes-capability-map.md` | ~20KB | 只读与当前问题相关的小节(如「外部工具目录」) |
| `test-prompts.json` | ~24KB | 按 `id` 搜索单条,不要整读 |

`conventions/*.json` 是数据文件(schema、考题集),不是技能;只在某条公约引用它时才读。

## 任务路由:遇到什么问题,先读什么

| 症状 / 任务 | 先读 | 需要时再读 |
|:---|:---|:---|
| Cron 一夜烧光 token、重试停不下来 | `conventions/budget-guardrail.md` | `starter-kits/cron-production/budget/budget_guard.py` |
| Cron 重跑产生重复数据 | `conventions/cron-job-pattern.md` | `starter-kits/cron-production/scripts/idempotency.py` |
| 跨运行要记住进度 / STATE.md 越来越长 | `conventions/state-file-pattern.md` | `conventions/state-schema.json` |
| 长任务中途挂了,从哪恢复 | `conventions/checkpoint-pattern.md` | `conventions/state-file-pattern.md` |
| 错误日志太长,Agent 失焦 | `conventions/error-compact-pattern.md` | `starter-kits/cron-production/recovery/error_compact.py` |
| 输出质量不稳定、要独立验收 | `conventions/maker-checker.md` | `starter-kits/maker-checker/orchestrator/handoff.py` |
| 多个 Agent 写同一文件互相覆盖 | `conventions/multi-agent-isolation.md` | `conventions/maker-checker.md`(单写者交接) |
| 低置信度 / 高风险操作要人兜底 | `conventions/human-escalation.md` | `conventions/decision-contract.md` |
| 判断该不该执行、阈值怎么定 | `conventions/decision-contract.md` | `conventions/observability-trace.md` |
| 事后查不到 Agent 为什么这么做 | `conventions/observability-trace.md` | `conventions/trace-schema.json` |
| 均值/聚合/批量变换该谁做 | `conventions/control-flow-separation.md` | — |
| 密钥放哪、能不能写进技能 | `conventions/secret-management.md` | — |
| 日志/STATE 里有隐私、要清理 | `conventions/data-retention-privacy.md` | — |
| 要改一个已有技能 | `conventions/evolution-gate.md` | `conventions/skill-evolution.md` |
| 技能 v1→v2 不破坏旧用法 | `conventions/skill-evolution.md` | — |
| 用运营数据优化技能 | `conventions/data-driven-optimization.md` | `conventions/evolution-gate.md` |
| Hermes 自更新后出问题 | `conventions/self-update-pattern.md` | — |
| 记忆该存什么、跨会话怎么找回 | `conventions/memory-os-pattern.md` | `conventions/recall_schema.json` |
| Hermes 新工具该对应哪个模式 | `conventions/hermes-capability-map.md` | — |
| 不确定该用哪些模式、怎么组合 | `conventions/pattern-composition.md` | `stacks/index.md` |
| 想知道常见错误做法 | `conventions/anti-patterns.md` | — |

## 维护本仓库:改什么,读什么

| 要改 | 读 | 改完跑 |
|:---|:---|:---|
| 回归判定逻辑 | `scripts/run_regression.py` 的 `judge` | `python -m pytest tests/test_run_regression.py tests/test_golden_self_check.py` |
| LLM 判定 | `scripts/llm_judge.py`(开头的设计说明) | `python -m pytest tests/test_llm_judge.py` |
| 回归条目 | `test-prompts.json` 中对应 `id` | 同上;`expected` 必须能过自己的条目 |
| 审计打分 | `cli/hpp.py` 的 `run_audit`、`audit/scoring/readiness-score.md` | `python -m pytest tests/test_hpp_audit.py` |
| 安装到 Hermes | `cli/hpp_install.py` | `python -m pytest tests/test_hpp_install.py` |
| 新增 / 改名公约 | `CONTRIBUTING.md`「质量标准」 | `python scripts/check_docs_consistency.py`、`python -m pytest tests/test_agents_md.py` |
| 行为录制 | `tests/recordings/README.md` | `python scripts/run_regression.py --backend replay --recordings tests/recordings --require-manifest` |

新增公约时**必须**在上面的「任务路由」里加一行:`tests/test_agents_md.py` 会检查每条公约都能从本文件找到。

## 核心能力

| 能力 | 入口点 |
|:---|:---|
| 回归反测集 | `test-prompts.json`(36 条,含 assertions/forbidden) |
| 模板 | `templates/` |
| 设计模式 | `patterns/` |
| 实战示例 | `examples/` |
| 公众号文章流水线 | `examples/wechat-article-pipeline.md` |
| 🚀 Starter Kits(6 个可复制骨架) | `starter-kits/`(入口 `starter-kits/index.md`) |
| 🚀 Production Stacks(5 个官方组合) | `stacks/`(入口 `stacks/index.md`) |
| 🚀 10-Minute Quick Start | `quickstart.md` |
| 🚀 Production Recipes(7 个完整方案) | `recipes/`(入口 `recipes/index.md`) |
| 🚀 Production Audit + Readiness Score | `audit/audit.md` |
| 🚀 兼容性矩阵 | `compatibility/README.md` |
| 🚀 hpp CLI(init/add/install/validate/audit/doctor) | `cli/hpp.py` |

## 你的角色

- **新用户路径**:读 `quickstart.md` → 复制 starter-kit → 按验证清单跑通
- **装进 Hermes**:`cli/hpp install` → `cli/hpp install --verify`(一个技能一个目录)
- **阅读 `conventions/` 理解工程模式** — 这些是可执行的技能文件
- **阅读 `patterns/` 理解方法论** — 这些是设计决策的上下文
- **使用 `templates/` 快速起步** — 填空即用
- **选场景方案** — 先看 `stacks/` 组合,再看 `recipes/` 完整方案
- **验收项目** — `cli/hpp audit` 出五维得分,`audit/checks/checklist.md` 逐项核对

## 约束

- 不要修改 `conventions/` 文件的内容来绕过设计意图;改公约先过 `conventions/evolution-gate.md`
- 所有 Cron 任务必须按 L1→L2→L3 阶段(`hpp_stage`)逐级上线
- Cron 的迭代数与 token 上限由脚本的退出码执行,不靠提示词提醒
- Maker 和 Checker 必须是独立的 Agent 实例,且不共享可写文件(STATE.md 只由 orchestrator 写)
- 错误信息必须压缩后写入上下文
