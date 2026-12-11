# hpp CLI — Hermes Production Patterns 工具链

> v2.0 P2 Deliverable:让 Pattern 从文档变成命令。

```bash
# 直接运行(仓库内)
cli/hpp --help

# 或加入 PATH
ln -s "$(pwd)/cli/hpp" ~/.local/bin/hpp
hpp --help
```

## 命令

### hpp init — 初始化 Starter Kit

```bash
hpp init cron-production ~/my-cron-agent
```

从 `starter-kits/<kit>/` 复制骨架到目标目录(目标必须为空)。

### hpp add — 给现有项目加 Pattern

```bash
hpp add maker-checker ~/my-agent
```

可选 pattern:

| pattern | 内容 |
|:---|:---|
| maker-checker | maker/checker 角色 + schema + red-flags + 反测 |
| error-compact | recovery/ 错误压缩与自愈 |
| regression-suite | regression/ 反测集 + test-prompts.json |
| checkpoint | checkpoint-pattern 公约 |
| cron-production | monitor/ 监控骨架 |

### hpp validate — 工程结构校验

```bash
hpp validate ~/my-agent
```

检查:SKILL frontmatter(name/description/version)、STATE.md 存在性、JSON/YAML 可解析、疑似真实密钥泄漏。

### hpp audit — Production Readiness Score

```bash
hpp audit ~/my-agent
```

```text
╔══════════════════════════╗
║ Production Readiness     ║
╚══════════════════════════╝
Reliability      ██████████ 25
Observability    ██████░░░░ 12
...

Score: 68/100
Grade: Needs Hardening

Missing evidence:
  A3 [Reliability] 静默失败防护(monitor/alert 路径)

Recommended:
  hpp add cron-production
```

评分模型:`audit/scoring/readiness-score.md`;检查单:`audit/checks/checklist.md`。

### hpp install — 装进 Hermes

```bash
hpp install                     # → ~/.hermes/skills/hermes-production-patterns/<name>/SKILL.md
hpp install --only a,b          # 只装部分公约
hpp install --verify            # 按 Hermes 规则扫描,列出能被发现的技能;平铺残留会被标出
hpp install --dry-run           # 只打印会写什么
hpp install --uninstall         # 只删 hpp 写入且未改动的文件
hpp install --target DIR        # 换目录(测试、或 skills.external_dirs 指向的共享目录)
```

一个技能一个目录,`SKILL.md` 在目录里——这是 Hermes 唯一会索引的结构。`.hpp-install.json` 记录写入文件的 sha256:你改过的技能,重装会拒绝覆盖(`--force` 才覆盖);同名但不是 hpp 装的目录也会拒绝。全部检查通过才写入,不会装一半。

### hpp doctor — 环境诊断

```bash
hpp doctor            # CI / 开发机:只有必需项失败才退出 1
hpp doctor --strict   # 跑 agent 的那台机器:可选项也算必需
```

检查分两类:

| 类别 | 检查项 | 缺失时 |
|:---|:---|:---|
| 必需 | Python ≥ 3.9、HPP 仓库完整(`conventions/` + `starter-kits/`) | `✗`,退出码 1 |
| 可选 | hermes CLI、git、`~/.hermes/skills`、PyYAML | `–`,不失败;`--strict` 下变 `✗` |

CI 里不要再写 `hpp doctor || true`:它会把必需项的失败一起吞掉。

## 设计约定

- 纯 stdlib,零依赖(PyYAML 可选,仅影响 validate 的 yaml 检查)
- 只读写用户指定的目标目录;`hpp add` 对已存在文件跳过不覆盖
- 审计证据来自解析产物(STATE.md 段落、运行记录、schema、测试),不认关键词;判定标准见 `audit/scoring/readiness-score.md`
