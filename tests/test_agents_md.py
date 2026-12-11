"""AGENTS.md is the router an agent reads first — it must not rot.

Before this test existed, five conventions (budget-guardrail among them, the
one written for the $47 incident) could not be reached from AGENTS.md at all,
so an agent following the file never found them.
"""

import re

MAX_BYTES = 8000          # it is also the behavioural-regression system prompt
BIG_FILE_BYTES = 40_000   # files this large must come with a reading strategy
SKIP_DIRS = {".git", "node_modules", "site", "__pycache__", ".venv"}
SKIP_FILES = {"package-lock.json"}


def _agents(root):
    return (root / "AGENTS.md").read_text(encoding="utf-8")


def test_every_path_named_in_agents_md_exists(root):
    text = _agents(root)
    paths = set(re.findall(r"`([A-Za-z0-9_./-]+\.(?:md|json|py|js|yml))`", text))
    assert paths, "no paths found — did the table format change?"
    missing = sorted(p for p in paths if not (root / p).exists())
    assert not missing, f"AGENTS.md points at files that do not exist: {missing}"


def test_every_convention_is_routed(root):
    routing = _agents(root).split("## 维护本仓库")[0]
    unrouted = sorted(p.stem for p in (root / "conventions").glob("*.md")
                      if f"conventions/{p.name}" not in routing)
    assert not unrouted, f"add these to the routing table in AGENTS.md: {unrouted}"


def test_agents_md_stays_small(root):
    size = len(_agents(root).encode("utf-8"))
    assert size <= MAX_BYTES, f"AGENTS.md is {size} bytes (limit {MAX_BYTES}); route, don't inline"


def test_every_big_file_has_a_reading_strategy(root):
    """A new 50KB file an agent would read whole must be listed with how to read it."""
    text = _agents(root)
    unlisted = []
    for p in root.rglob("*"):
        if not p.is_file() or p.name in SKIP_FILES:
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.suffix not in {".md", ".py", ".json", ".js"}:
            continue
        rel = p.relative_to(root).as_posix()
        if p.stat().st_size > BIG_FILE_BYTES and f"`{rel}`" not in text:
            unlisted.append(f"{rel} ({p.stat().st_size} bytes)")
    assert not unlisted, f"list these in AGENTS.md「上下文预算」: {unlisted}"
