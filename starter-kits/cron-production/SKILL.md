---
maturity: experimental
name: {job-name}
description: 定时任务执行技能:有状态、幂等、可断点恢复
version: 1.0.0
triggers:
  - "scheduled: {job-name}"
tools:
  - terminal
  - read_file
  - write_file
  - process
mutating: true
---

# {Job Name}

## 执行协议

### Pre-flight(预算闸门 → 幂等闸门)
0. `python budget/budget_guard.py preflight --run-id {job}-{YYYYMMDD}-{batch}`
   - 退出码 ≥ 20 → **本轮不跑**:记 runs.log 一行 `stopped`,发告警,结束。不要重试
   - 输出 `status=degraded` → 按输出里的 `degrade` 切小模型/降低重试后继续
1. 生成本轮 key `{YYYYMMDD}-{batch}`
2. `python scripts/idempotency.py check --step {step} --key <key>`
   - 退出码 10 → 本轮已处理,记 runs.log 一行 `skipped` 后退出(不是失败)
   - 退出码 0 → 继续
   - 查重由脚本做字符串比较,不要让模型自己读 STATE.md 判断「做过没有」

### Execute(带检查点 + 每步过预算)
1. 执行主逻辑,每处理 `CHECKPOINT_EVERY` 个单元写回 STATE.md
   - 每完成一步(一次 LLM/工具调用)执行 `python budget/budget_guard.py tick --run-id <同上> --tokens <本步用量>`,本步失败加 `--failed`
   - 退出码 ≥ 20 → **立即停止**,写检查点,进 Post-flight 的失败分支。这是硬上限,不由模型判断「再试一次」
2. 中间产物落盘 `reports/{date}/`,不占上下文

### Post-flight
1. 汇总结果 → 写 STATE.md(进度 + `budget status` 输出的 `status`)
2. **全部成功后**才 `python scripts/idempotency.py record --step {step} --key <key>`;中途失败不记 key,下一轮会重试这一批
   - 紧接着 `python scripts/idempotency.py prune --keep-days 30`:把 30 天前的 key 移到 `idempotency-archive.log`,STATE.md 只留近期窗口。归档仍参与查重,只是不再进上下文
3. Monitor 记录成功;失败 → error_compact 压缩 → recovery 重试

## 陷阱
- 无幂等键直接跑 → 重跑即重复
- 失败静默 → Monitor 必须记录
- 错误全文进上下文 → 先压缩
- 只在提示词里写「注意预算」→ 模型不会停;上限必须由 budget_guard 的退出码执行
- Idempotency Keys 只增不减 → STATE.md 越跑越长,每轮读进上下文的 token 一直涨;用 `prune` 控制窗口,不要手删(手删会让旧批次重跑)
- 退出码 23(连续失败熔断)后自动重跑 → 必须人工确认后 `budget_guard.py reset-failures`
