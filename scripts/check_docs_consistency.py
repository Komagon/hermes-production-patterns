#!/usr/bin/env python3
"""Check that the numbers the docs claim match the repository.

A repo whose selling point is "no drift" should not drift on its own counts.
Every claim below is a number that has silently gone stale at least once.

Usage:
    python scripts/check_docs_consistency.py
"""

import json
import re
import subprocess
import sys
from pathlib import Path

# Windows pipes and redirects default to the locale code page (cp1252 on an
# en-US machine), so any non-ASCII output raises UnicodeEncodeError. Real
# consoles already go through WriteConsoleW, so forcing UTF-8 here only
# normalises pipes, redirects and CI logs.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[1]

failures = []
notes = []


def ok(msg):
    print(f"  [PASS] {msg}")


def fail(msg):
    print(f"  [FAIL] {msg}")
    failures.append(msg)


def skip(msg):
    print(f"  [SKIP] {msg}")
    notes.append(msg)


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def claims(pattern, text):
    """All integers captured by a pattern, ignoring version-like prefixes."""
    return {int(m) for m in re.findall(pattern, text)}


def check_count(label, expected, patterns):
    """Every number claimed next to `label` must equal `expected`."""
    seen = set()
    for doc, pattern in patterns:
        text = read(doc)
        found = claims(pattern, text)
        if not found:
            skip(f"{label}: no match for /{pattern}/ in {doc}")
            continue
        seen |= found
        for n in sorted(found):
            if n != expected:
                fail(f"{label}: {doc} claims {n}, actual {expected}")
    if seen and seen == {expected}:
        ok(f"{label} = {expected} ({', '.join(d for d, _ in patterns)})")


print("=== docs consistency ===")

conv = sorted(p for p in (ROOT / "conventions").glob("*.md"))
check_count("conventions", len(conv), [
    # Both the prose ("全部 21 个公约") and the repo tree use this phrasing now;
    # the tree used to say "20 个 pattern" and drifted for months because no
    # pattern looked at it.
    ("README.md", r"(\d+)\s*个公约"),
    ("README.en.md", r"(?<![\d.])(\d+)\s+conventions"),
    ("README.en.md", r"(?<![\d.])(\d+)\s+patterns\b"),
])

anti = len(re.findall(r"^## \d+\.", read("conventions/anti-patterns.md"), re.M))
check_count("anti-patterns", anti, [
    ("README.md", r"(\d+)\s*条常见错误实践"),
    ("README.en.md", r"(?<![\d.])(\d+)\s+common error practices"),
])

kits = sorted(p for p in (ROOT / "starter-kits").iterdir() if p.is_dir())
check_count("starter kits", len(kits), [
    ("README.md", r"(\d+)\s*个\s*Starter Kits"),
    ("README.en.md", r"(?<![\d.])(\d+)\s+Starter Kits"),
    ("AGENTS.md", r"(\d+)\s*个可复制骨架"),
])

# AGENTS.md is what an agent reads first; a wrong count there misroutes it.
stacks = [p for p in (ROOT / "stacks").glob("*.md") if p.name != "index.md"]
check_count("stacks", len(stacks), [("AGENTS.md", r"(\d+)\s*个官方组合")])
recipes = [p for p in (ROOT / "recipes").glob("*.md") if p.name != "index.md"]
check_count("recipes", len(recipes), [("AGENTS.md", r"(\d+)\s*个完整方案")])

prompts = json.loads(read("test-prompts.json"))
check_count("test prompts", len(prompts), [
    ("README.md", r"(\d+)\s*条回归反测提示词"),
    ("README.en.md", r"(?<![\d.])(\d+)\s+regression test prompts"),
    ("AGENTS.md", r"test-prompts\.json`\s*\((\d+)\s*条"),
])

# Version must agree across package.json, CHANGELOG and git tags.
pkg_version = json.loads(read("package.json"))["version"]
m = re.search(r"^## v(\d+\.\d+\.\d+)", read("CHANGELOG.md"), re.M)
if not m:
    fail("CHANGELOG.md: no '## vX.Y.Z' heading found")
else:
    changelog_version = m.group(1)
    if changelog_version == pkg_version:
        ok(f"version {pkg_version} matches CHANGELOG")
    else:
        fail(f"version mismatch: package.json {pkg_version} vs CHANGELOG {changelog_version}")

    try:
        tags = subprocess.run(["git", "tag", "--list"], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        tags = []
    if not tags:
        skip("git tags unavailable (shallow clone or no git) — tag check skipped")
    elif f"v{pkg_version}" in tags:
        ok(f"tag v{pkg_version} exists")
    else:
        fail(f"missing tag v{pkg_version} (latest release is not tagged)")

# Every convention must carry the frontmatter fields the linter requires.
missing = []
for p in conv:
    text = p.read_text(encoding="utf-8")
    fm = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if not fm:
        missing.append(f"{p.name}: no frontmatter")
        continue
    for key in ("name", "description", "version", "maturity"):
        if not re.search(rf"^{key}\s*:", fm.group(1), re.M):
            missing.append(f"{p.name}: missing {key}")
if missing:
    for m_ in missing:
        fail(f"frontmatter: {m_}")
else:
    ok(f"frontmatter complete for {len(conv)} conventions")

# One maturity field, one stage field — and the README tables follow them.
#
# There used to be two frontmatter keys that both rendered as "Maturity":
# `maturity` (how proven: battle-tested/beta/experimental) and `hpp_maturity`
# (which agent stage: L1/L2/L3). The second is now `hpp_stage`; the README
# emoji tables are checked against `maturity` so they cannot drift again.
MATURITY_VALUES = {"battle-tested", "beta", "experimental"}
STAGE_VALUES = {"L1", "L2", "L3"}
MATURITY_EMOJI = {"🟢": "battle-tested", "🟡": "beta", "🔵": "experimental"}

fm_maturity = {}
problems = []
for p in conv:
    fm = re.match(r"\A---\n(.*?)\n---\n", p.read_text(encoding="utf-8"), re.S)
    if not fm:
        continue
    body = fm.group(1)
    mat = re.search(r"^maturity:\s*(\S+)", body, re.M)
    stage = re.search(r"^hpp_stage:\s*(\S+)", body, re.M)
    if re.search(r"^hpp_maturity:", body, re.M):
        problems.append(f"{p.name}: `hpp_maturity` was renamed to `hpp_stage`")
    if mat and mat.group(1) not in MATURITY_VALUES:
        problems.append(f"{p.name}: maturity {mat.group(1)!r} not in {sorted(MATURITY_VALUES)}")
    if not stage:
        problems.append(f"{p.name}: missing hpp_stage (L1/L2/L3)")
    elif stage.group(1) not in STAGE_VALUES:
        problems.append(f"{p.name}: hpp_stage {stage.group(1)!r} not in {sorted(STAGE_VALUES)}")
    if mat:
        fm_maturity[p.stem] = mat.group(1)
if problems:
    for pr in problems:
        fail(f"maturity/stage: {pr}")
else:
    ok(f"maturity + hpp_stage valid for {len(conv)} conventions")

for doc in ("README.md", "README.en.md"):
    table = {}
    for line in read(doc).splitlines():
        if not line.lstrip().startswith("|"):
            continue
        m = re.search(r"conventions/([\w-]+)\.md", line)
        emoji = [e for e in MATURITY_EMOJI if e in line]
        if m and len(emoji) == 1:
            table[m.group(1)] = MATURITY_EMOJI[emoji[0]]
    drift = [f"{s}: {doc} says {v}, frontmatter says {fm_maturity.get(s)}"
             for s, v in sorted(table.items()) if fm_maturity.get(s) != v]
    absent_rows = sorted(set(fm_maturity) - set(table))
    for d in drift:
        fail(f"maturity table: {d}")
    for s in absent_rows:
        fail(f"maturity table: {doc} has no row for conventions/{s}.md")
    if not drift and not absent_rows:
        ok(f"{doc} maturity table matches frontmatter ({len(table)} rows)")

# Generated pages must derive counts, not hardcode them: the site said
# 「全部 15 条公约」 for months after the 16th was added.
hardcoded = re.findall(r"\d+\s*条公约|\d+\s+conventions", read("scripts/build_docs.py"))
if hardcoded:
    fail(f"scripts/build_docs.py hardcodes a convention count: {hardcoded}")
else:
    ok("site templates derive the convention count")

# Files the project promises to ship. A missing one is a broken promise, not a
# missing file: SECURITY.md is referenced from the repo's own threat model, and
# dependabot.yml silently does nothing when absent.
REQUIRED_FILES = [
    "SECURITY.md",
    ".github/dependabot.yml",
    ".gitattributes",
    "pytest.ini",
    "tests/requirements-dev.txt",
    "scripts/run_regression.py",
    "scripts/gate_summary.py",
    ".github/actions/readiness-gate/action.yml",
]
absent = [f for f in REQUIRED_FILES if not (ROOT / f).exists()]
if absent:
    for f in absent:
        fail(f"required file missing: {f}")
else:
    ok(f"all {len(REQUIRED_FILES)} required files present")

print()
if failures:
    print(f"docs consistency FAIL ({len(failures)} problem(s))")
    sys.exit(1)
print(f"docs consistency PASS ({len(notes)} skipped)")
sys.exit(0)