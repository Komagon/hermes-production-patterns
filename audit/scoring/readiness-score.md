# Production Readiness Score — 评分模型 v2.0

> 五维加权 100 分制。`cli/hpp audit` 与人工审计共用本模型,保证口径一致。

## 维度与权重

| 维度 | 权重 | 数据来源 |
|:---|:---:|:---|
| Reliability | 25 | audit/checks/checklist.md A 组 |
| Observability | 20 | B 组 |
| Recoverability | 20 | C 组 |
| Quality | 20 | D 组 |
| Evolution | 15 | E 组 |

## 计分规则

1. 每个检查项判为三档:**full**(满分)、**partial**(一半)、**none**(0)。判定标准见下表
2. 维度得分 = 组内得分 / 组内满分 × 维度权重
3. 总分 = 五维之和(取整)
4. 显示:总分 + 五维条形图(░█ 十格);`-v` 逐项显示 ✓ / ◐ / ✗ 与证据来源

## 证据判定(v2.0)

v1.0 只要关键词出现在任意文件里就给分:一句「本项目暂无 idempotency、没有 monitor……」能拿 100 分。v2.0 每一项都**解析产物**,散文(包括否认某个模式的散文)一律不得分。

| # | full(满分) | partial(一半) |
|:--|:---|:---|
| A1 | `STATE.md` 的 Idempotency Keys 段有符合格式的真实键,**且**有代码读取幂等键 | 二者缺一 |
| A2 | 有以 idempotent / dedup / rerun 命名的测试,**且**它 import 或运行了项目代码 | 测试存在但不碰项目代码 |
| A3 | 配置文件里 `alert*` 为真值,**且**有代码调用 alert / notify / webhook 或写运行日志 | 只有配置,或只有代码 |
| B1 | ≥3 条可解析的运行记录(`ISO时间 \| status \| …` 或 JSONL 带 status) | 1–2 条 |
| B2 | 运行记录里至少一条失败状态,或 STATE.md Recovery 段记录了真实的 Last failure | 只有失败处理代码(重试/错误压缩),从没记录过失败 |
| B3 | 指标表 ≥3 行带实测数值 | 指标已定义但未测 |
| C1 | STATE.md 有 Current Run / Progress 段,且 Last run 是真实 ISO 时间 | 段落齐全但仍是模板 |
| C2 | 有以 checkpoint / resume / restart / recover 命名、并调用项目代码的测试 | 只有检查点代码,没有测试 |
| C3 | 回滚/部署文档 ≥3 个具体步骤,**且**有快照/备份代码或 `snapshots/` 目录 | 只有文档,或只有机制 |
| D1 | 合法 JSON Schema,且被代码、配置或 PROMPT/SKILL 文件引用 | 合法但没人引用 |
| D2 | checker 角色提示词与 maker 角色提示词在不同目录、内容不同 | 只有 checker |
| D3 | 红线清单 ≥3 条具体规则(不含「示例」和占位) | 1–2 条 |
| E1 | 反测集 ≥3 条同时含 prompt 和非空 assertions | 有条目但不足 3 条有效 |
| E2 | 基线文件 ≥2 个实测数值(`success=96%` 这类) | 文件存在但没有数值 |
| E3 | 闸门记录里至少一行同时有日期和判定(PASS / FAIL / Deploy / Rollback / 通过 / 拒绝) | 闸门表存在但没有判定记录 |

**占位符一律不算数据**:`{...}`、`(填)`、`__`、`xx`、`☐`、`TODO`、`<...>`。所以 `hpp init` 出来的骨架是模板,分数应当很低,这是设计目标,不是 bug。

**已知局限**(写下来,免得有人把分数当成更多的东西):
- 代码引用只排除了整行注释,docstring 里写出标识符仍会被匹配;
- 手写的运行日志和真实日志无法区分;
- 审计证明项目**具备这些部件**,不证明它们能工作。能不能工作看测试和行为回归(`scripts/run_regression.py`)。
- 以 `def run_audit` 为标记,vendored 进项目的 hpp 自身源码不计入代码证据。

## 条形图渲染

```text
Reliability        █████████░ 90
```

- 十格:每格 = 10 分
- 得分换算成 0-100 显示(该维度的百分比)

## 建议生成规则

缺失项 → 推荐命令映射:

| 缺失 | 建议 |
|:---|:---|
| D1/D2/D3 | `hpp add maker-checker` |
| A3/B1/B2 | `hpp add cron-production`(monitor/recovery) |
| C1/C2 | `hpp add checkpoint` |
| E1/E2/E3 | `hpp add regression-suite` |
| A1/A2 | `hpp add cron-production` |

## 版本化

- 模型变更(权重/检查项)必须 bump 本文件版本号并更新 CHANGELOG
- 历史得分只在同版本模型内可比;跨版本比较需重跑审计
