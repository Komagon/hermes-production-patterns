# Cron Production Agent Starter Kit

> 定时自主运行的 Agent:可靠触发 + 状态 + 断点 + 错误压缩 + 监控。
> 适合:每日/每周定时任务,失败必须可发现、可恢复。

## Patterns Used

| Pattern | 文件 | 作用 |
|:---|:---|:---|
| Cron Job | `cron-config.example` | 幂等、防重复、防静默失败的调度 |
| State File | `STATE.md` | 跨运行进度与幂等键 |
| Idempotency Gate | `scripts/idempotency.py` | 查重与记 key 由脚本做;成功后才记,失败的批次下轮重试;`prune` 把旧 key 移入归档,STATE.md 不无限增长 |
| Checkpoint | `recovery/` | 中断后从断点恢复 |
| Error Compact | `recovery/error_compact.py` | 失败不污染上下文 |
| Monitor | `monitor/` | 失败可观测,不静默 |
| Budget Guardrail | `budget/budget_guard.py` + `budget/budget.json` | 迭代上限、单次/周期 token 上限、连续失败熔断,用退出码强制执行 |

## 安装

```bash
cp -r starter-kits/cron-production ~/my-cron-agent
cd ~/my-cron-agent
# 1. 编辑 cron-config.example 里的 schedule / prompt / skills
# 2. 复制为真实调度配置(Hermes cron 或系统 crontab)
# 3. 按 STATE.md 模板初始化状态
```

## 三段式设计(Pre-flight / Execute / Post-flight)

```
Pre-flight  预算闸(budget_guard preflight) → 读 STATE → 幂等键查重 → 确认本批未处理
Execute     按 SKILL 执行 → 每步 budget_guard tick → 每步写回 STATE(检查点)
Post-flight 汇总结果 → Monitor 记录成败 → 失败进入 recovery
```

## 验证

- [ ] 手动重跑不产生重复数据(幂等键生效):同一 key 跑两次,第二次 `idempotency.py check` 退出码 10
- [ ] 跑 `prune --keep-days 1 --today <明天>` 后,STATE.md 里的 key 移到 `idempotency-archive.log`,同一 key 再 `check` 仍是退出码 10
- [ ] `python -m pytest tests/` 全绿(幂等 + 预算两组测试)
- [ ] 中途 kill 后从断点恢复,不重头跑
- [ ] 失败时 Monitor 有记录/告警,不静默
- [ ] 错误以压缩摘要进上下文,非全文
- [ ] 把 `budget.json` 的 `max_iterations` 改成 2,跑一次,第 2 步后退出码为 21 并停止
- [ ] 预算耗尽后下一轮 preflight 直接拒跑(退出码 20),不是跑到一半才停
- [ ] `python -m pytest tests/test_budget_guard.py` 全绿

> 这一节对应失败复盘 [一夜烧掉 $47 token](../../examples/failures/runaway-cron-tokens.md):提示词里写「注意预算」拦不住重试循环,能拦住的是一个会以非零码退出的进程。
