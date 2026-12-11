"""hpp install — put the conventions into Hermes as real skills.

Hermes discovers a skill by a directory that contains SKILL.md:

    ~/.hermes/skills/<category>/<skill-name>/SKILL.md

The README used to copy conventions/*.md flat into one folder
(`~/.hermes/skills/hermes-production-patterns/maker-checker.md`, ...). None of
those files is named SKILL.md and none sits in its own directory, so Hermes
indexed zero skills and `/skill maker-checker` could not resolve. This module
builds the layout Hermes expects:

    <target>/                       default ~/.hermes/skills/hermes-production-patterns
    ├── maker-checker/SKILL.md
    ├── state-file-pattern/SKILL.md
    │   └── references/state-schema.json   (data files the convention names)
    ├── ...
    └── .hpp-install.json           what hpp wrote, with sha256 — so a re-install
                                    never silently overwrites a skill you edited

Commands (via cli/hpp.py):
    hpp install [--target DIR] [--only a,b] [--force] [--dry-run]
    hpp install --verify   [--target DIR]   re-scan the target the way Hermes does
    hpp install --uninstall [--target DIR]  remove only unmodified files hpp wrote
"""

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HPP_ROOT = Path(__file__).resolve().parents[1]
CATEGORY = "hermes-production-patterns"
MANIFEST = ".hpp-install.json"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

OK, CONFLICT, USAGE = 0, 1, 2


def default_target() -> Path:
    return Path.home() / ".hermes" / "skills" / CATEGORY


def _frontmatter(text: str):
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    return m.group(1) if m else None


def _field(fm: str, key: str):
    m = re.search(rf"^{key}:\s*(.+)$", fm, re.M)
    return m.group(1).strip().strip("\"'") if m else None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plan(root: Path = HPP_ROOT, only=None):
    """([(name, {relpath: bytes})], [errors]) for every convention to install."""
    conv = Path(root) / "conventions"
    data_files = sorted(p for p in conv.iterdir() if p.is_file() and p.suffix != ".md")
    items, errors = [], []
    for md in sorted(conv.glob("*.md")):
        text = md.read_text(encoding="utf-8")
        fm = _frontmatter(text)
        if fm is None:
            errors.append(f"{md.name}: no YAML frontmatter")
            continue
        name, desc = _field(fm, "name"), _field(fm, "description")
        if name != md.stem:
            errors.append(f"{md.name}: frontmatter name {name!r} must equal the file name "
                          f"(it becomes both the directory and the /slash command)")
            continue
        if not NAME_RE.match(name):
            errors.append(f"{md.name}: name {name!r} must match {NAME_RE.pattern}")
            continue
        if not desc:
            errors.append(f"{md.name}: no description (Hermes shows it in the skill index)")
            continue
        files = {"SKILL.md": md.read_bytes()}
        for d in data_files:
            if d.name in text:
                files[f"references/{d.name}"] = d.read_bytes()
        items.append((name, files))
    if only:
        wanted = [n.strip() for n in only if n.strip()]
        known = {n for n, _ in items}
        unknown = [n for n in wanted if n not in known]
        if unknown:
            errors.append(f"unknown convention(s): {', '.join(unknown)}")
        items = [(n, f) for n, f in items if n in wanted]
    return items, errors


def _load_manifest(target: Path) -> dict:
    p = target / MANIFEST
    if not p.is_file():
        return {"skills": {}}
    data = json.loads(p.read_text(encoding="utf-8"))
    data.setdefault("skills", {})
    return data


def _write_manifest(target: Path, data: dict) -> None:
    data["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (target / MANIFEST).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _version(root: Path) -> str:
    try:
        return json.loads((Path(root) / "package.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "unknown"


def install(target: Path, only=None, force=False, dry_run=False, root: Path = HPP_ROOT, out=print) -> int:
    target = Path(target).expanduser()
    items, errors = plan(root, only)
    if errors:
        for e in errors:
            out(f"✗ {e}")
        return USAGE
    manifest = _load_manifest(target)
    owned = manifest["skills"]

    # Decide everything before writing anything: a half-applied install is
    # worse than a refused one.
    writes, conflicts, unchanged = [], [], 0
    for name, files in items:
        sdir = target / name
        if sdir.exists() and name not in owned and not force:
            conflicts.append(f"{name}/ exists and was not installed by hpp")
            continue
        recorded = (owned.get(name) or {}).get("files", {})
        for rel, data in files.items():
            dest = sdir / rel
            if dest.is_file():
                current = _sha(dest.read_bytes())
                if current == _sha(data):
                    unchanged += 1
                    continue
                if recorded.get(rel) != current and not force:
                    conflicts.append(f"{name}/{rel} was edited after install")
                    continue
            writes.append((name, rel, dest, data))

    if conflicts:
        for c in conflicts:
            out(f"✗ {c}")
        out("nothing written — re-run with --force to overwrite (your copies are replaced)")
        return CONFLICT

    for name, rel, dest, data in writes:
        out(f"  {'would write' if dry_run else 'write'} {dest.relative_to(target).as_posix()}")
    if dry_run:
        out(f"dry run: {len(writes)} file(s) would be written, {unchanged} unchanged")
        return OK

    for name, rel, dest, data in writes:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    for name, files in items:
        owned[name] = {"files": {rel: _sha(data) for rel, data in files.items()}}
    manifest["hpp_version"] = _version(root)
    target.mkdir(parents=True, exist_ok=True)
    _write_manifest(target, manifest)

    out(f"✓ {len(items)} skill(s) in {target} ({len(writes)} written, {unchanged} unchanged)")
    names = [n for n, _ in items]
    example = "maker-checker" if "maker-checker" in names else (names[0] if names else "maker-checker")
    out(f"  in Hermes: /reload-skills, then e.g. /{example}")
    return verify(target, out=out, quiet=True)


def scan(target: Path):
    """What Hermes would index under `target`: ([(name, desc, dir)], [problems])."""
    target = Path(target).expanduser()
    skills, problems, seen = [], [], {}
    if not target.is_dir():
        return [], [f"{target} does not exist"]
    for skill_md in sorted(target.rglob("SKILL.md")):
        if any(part.startswith(".") for part in skill_md.relative_to(target).parts):
            continue
        fm = _frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
        rel = skill_md.parent.relative_to(target).as_posix()
        if fm is None:
            problems.append(f"{rel}/SKILL.md: no frontmatter — Hermes cannot index it")
            continue
        name, desc = _field(fm, "name"), _field(fm, "description")
        if not name or not desc:
            problems.append(f"{rel}/SKILL.md: missing name or description")
            continue
        if name != skill_md.parent.name:
            problems.append(f"{rel}/SKILL.md: name {name!r} differs from its directory")
        if name in seen:
            problems.append(f"duplicate skill name {name!r} in {seen[name]} and {rel}")
        seen[name] = rel
        skills.append((name, desc, rel))
    # The old README layout: loose markdown next to the skill directories.
    for loose in sorted(target.glob("*.md")):
        problems.append(f"{loose.name}: loose file — Hermes ignores it (left over from the "
                        f"old flat install? delete it)")
    return skills, problems


def verify(target: Path, out=print, quiet=False) -> int:
    skills, problems = scan(target)
    if not quiet:
        for name, desc, rel in skills:
            out(f"  /{name:<28} {desc[:70]}")
    for p in problems:
        out(f"✗ {p}")
    if not skills:
        out(f"✗ no skills found under {target}")
        return CONFLICT
    if problems:
        return CONFLICT
    out(f"verify: {len(skills)} skill(s) discoverable")
    return OK


def uninstall(target: Path, out=print) -> int:
    target = Path(target).expanduser()
    manifest = _load_manifest(target)
    kept = 0
    for name, meta in sorted(manifest["skills"].items()):
        for rel, sha in sorted(meta.get("files", {}).items()):
            p = target / name / rel
            if not p.is_file():
                continue
            if _sha(p.read_bytes()) != sha:
                out(f"  keep {name}/{rel} (edited after install)")
                kept += 1
                continue
            p.unlink()
        for d in sorted((target / name).rglob("*"), reverse=True) + [target / name]:
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    if kept == 0 and (target / MANIFEST).is_file():
        (target / MANIFEST).unlink()
    else:
        manifest["skills"] = {}
        _write_manifest(target, manifest)
    out(f"✓ uninstalled ({kept} edited file(s) kept)")
    return OK


def register(sub) -> None:
    p = sub.add_parser("install", help="install conventions as Hermes skills (one dir per skill)")
    p.add_argument("--target", default="", help=f"default: ~/.hermes/skills/{CATEGORY}")
    p.add_argument("--only", default="", help="comma-separated convention names")
    p.add_argument("--force", action="store_true", help="overwrite skills you edited")
    p.add_argument("--dry-run", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--verify", action="store_true", help="list what Hermes would discover")
    g.add_argument("--uninstall", action="store_true", help="remove unmodified files hpp wrote")
    p.set_defaults(fn=cmd_install)


def cmd_install(args) -> int:
    target = Path(args.target).expanduser() if args.target else default_target()
    if args.verify:
        return verify(target)
    if args.uninstall:
        return uninstall(target)
    only = args.only.split(",") if args.only else None
    return install(target, only=only, force=args.force, dry_run=args.dry_run)
