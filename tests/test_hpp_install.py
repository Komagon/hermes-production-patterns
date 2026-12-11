"""hpp install — conventions become skills Hermes can actually discover.

The README used to copy conventions/*.md flat into one folder. Hermes indexes a
skill only when a directory contains SKILL.md, so that layout produced zero
skills and `/skill maker-checker` could not resolve. These tests pin the
directory-per-skill layout and the safety rules around re-installing.
"""

import json
import shutil


def _target(tmp_path):
    return tmp_path / "skills" / "hermes-production-patterns"


def _conventions(root):
    return sorted(p.stem for p in (root / "conventions").glob("*.md"))


def test_every_convention_becomes_a_discoverable_skill(run_cli, root, tmp_path):
    t = _target(tmp_path)
    code, out = run_cli("install", "--target", t)
    assert code == 0, out
    for name in _conventions(root):
        skill = t / name / "SKILL.md"
        assert skill.is_file(), name
        assert skill.read_bytes() == (root / "conventions" / f"{name}.md").read_bytes()
    code, out = run_cli("install", "--verify", "--target", t)
    assert code == 0, out
    assert f"verify: {len(_conventions(root))} skill(s) discoverable" in out
    assert "/maker-checker" in out


def test_referenced_data_files_travel_with_their_skill(run_cli, tmp_path):
    t = _target(tmp_path)
    assert run_cli("install", "--target", t)[0] == 0
    assert (t / "state-file-pattern" / "references" / "state-schema.json").is_file()
    assert (t / "observability-trace" / "references" / "trace-schema.json").is_file()
    assert not (t / "maker-checker" / "references").exists()


def test_the_old_flat_layout_is_reported_as_undiscoverable(run_cli, root, tmp_path):
    t = _target(tmp_path)
    t.mkdir(parents=True)
    for p in (root / "conventions").glob("*.md"):
        shutil.copy(p, t / p.name)  # exactly what the old README did
    code, out = run_cli("install", "--verify", "--target", t)
    assert code == 1, out
    assert out.count("loose file") == len(list((root / "conventions").glob("*.md")))
    assert "no skills found" in out


def test_reinstall_is_a_no_op(run_cli, tmp_path):
    t = _target(tmp_path)
    run_cli("install", "--target", t)
    code, out = run_cli("install", "--target", t)
    assert code == 0, out
    assert "(0 written," in out


def test_an_edited_skill_is_never_overwritten_silently(run_cli, tmp_path):
    t = _target(tmp_path)
    run_cli("install", "--target", t)
    skill = t / "maker-checker" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\n# local note\n", encoding="utf-8")
    code, out = run_cli("install", "--target", t)
    assert code == 1
    assert "edited after install" in out and "nothing written" in out
    assert "local note" in skill.read_text(encoding="utf-8")
    assert run_cli("install", "--target", t, "--force")[0] == 0
    assert "local note" not in skill.read_text(encoding="utf-8")


def test_a_foreign_skill_with_the_same_name_blocks_the_install(run_cli, tmp_path):
    t = _target(tmp_path)
    (t / "maker-checker").mkdir(parents=True)
    (t / "maker-checker" / "SKILL.md").write_text("mine", encoding="utf-8")
    code, out = run_cli("install", "--target", t)
    assert code == 1
    assert "not installed by hpp" in out
    assert (t / "maker-checker" / "SKILL.md").read_text(encoding="utf-8") == "mine"
    assert not (t / "state-file-pattern").exists()  # all-or-nothing


def test_only_installs_a_subset_and_rejects_unknown_names(run_cli, tmp_path):
    t = _target(tmp_path)
    code, out = run_cli("install", "--target", t, "--only", "maker-checker,state-file-pattern")
    assert code == 0, out
    assert sorted(p.name for p in t.iterdir() if p.is_dir()) == ["maker-checker", "state-file-pattern"]
    assert run_cli("install", "--target", t, "--only", "no-such-pattern")[0] == 2


def test_dry_run_writes_nothing(run_cli, tmp_path):
    t = _target(tmp_path)
    code, out = run_cli("install", "--target", t, "--dry-run")
    assert code == 0, out
    assert "would write maker-checker/SKILL.md" in out
    assert not t.exists()


def test_uninstall_keeps_edited_files(run_cli, tmp_path):
    t = _target(tmp_path)
    run_cli("install", "--target", t)
    edited = t / "maker-checker" / "SKILL.md"
    edited.write_text("edited", encoding="utf-8")
    code, out = run_cli("install", "--uninstall", "--target", t)
    assert code == 0, out
    assert edited.read_text(encoding="utf-8") == "edited"
    assert not (t / "state-file-pattern").exists()
    manifest = json.loads((t / ".hpp-install.json").read_text(encoding="utf-8"))
    assert manifest["skills"] == {}


def test_frontmatter_names_match_file_names(root):
    """The name is both the directory and the /slash command; they must agree."""
    import re
    for p in (root / "conventions").glob("*.md"):
        m = re.search(r"^name:\s*(\S+)", p.read_text(encoding="utf-8"), re.M)
        assert m and m.group(1) == p.stem, p.name
