"""Every workflow and action definition must at least be valid YAML.

Broken YAML in `.github/` fails silently: the workflow simply never runs, and
nothing on the default branch says so. That is how a repo can be "CI green"
while a workflow has not executed for weeks.
"""

import json

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW_DIR = ".github/workflows"
ACTION_DIR = ".github/actions"


def _load(path):
    # `on:` is a YAML 1.1 boolean, so PyYAML turns the key into True.
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _workflows(root):
    return sorted((root / WORKFLOW_DIR).glob("*.yml")) + \
        sorted((root / WORKFLOW_DIR).glob("*.yaml"))


def test_every_workflow_parses(root):
    files = _workflows(root)
    assert files, "no workflows found"
    for path in files:
        data = _load(path)
        assert isinstance(data, dict), f"{path.name}: not a mapping"
        assert "jobs" in data, f"{path.name}: no jobs"
        assert data["jobs"], f"{path.name}: empty jobs"
        triggers = data.get("on", data.get(True))
        assert triggers, f"{path.name}: no trigger"


def test_every_job_declares_a_runner_or_reuses_a_workflow(root):
    for path in _workflows(root):
        data = _load(path)
        for name, job in data["jobs"].items():
            assert "runs-on" in job or "uses" in job, \
                f"{path.name}: job '{name}' has neither runs-on nor uses"


def test_every_action_parses(root):
    actions = sorted((root / ACTION_DIR).glob("*/action.yml"))
    assert actions, "no composite actions found"
    for path in actions:
        data = _load(path)
        assert data["name"], f"{path}: no name"
        assert data["description"], f"{path}: no description"
        assert data["runs"]["using"] in ("composite", "node20", "node16", "docker"), \
            f"{path}: unsupported runner {data['runs']['using']}"
        if data["runs"]["using"] == "composite":
            assert data["runs"]["steps"], f"{path}: composite action with no steps"
            for step in data["runs"]["steps"]:
                assert "shell" in step, f"{path}: composite step without shell"


def test_dependabot_config_is_valid(root):
    path = root / ".github" / "dependabot.yml"
    assert path.is_file(), "dependabot.yml is missing"
    data = _load(path)
    assert data["version"] == 2
    updates = data["updates"]
    assert updates
    ecosystems = {u["package-ecosystem"] for u in updates}
    assert {"github-actions", "pip"} <= ecosystems
    for u in updates:
        assert u["schedule"]["interval"] in ("daily", "weekly", "monthly")
        # A dependabot directory that does not exist silently does nothing.
        target = root / u["directory"].lstrip("/")
        assert target.is_dir(), f"dependabot directory does not exist: {u['directory']}"


def test_security_policy_exists(root):
    text = (root / "SECURITY.md").read_text(encoding="utf-8")
    assert "Report a vulnerability" in text or "报告漏洞" in text
    assert "security/advisories/new" in text


def test_reusable_workflow_pins_the_current_release(root):
    """A caller who pins the reusable workflow must get the matching action.

    readiness-gate.yml hardcodes the action tag so that `@vX.Y.Z` behaviour is
    frozen end to end. That promise only holds if the tag moves with the
    version — which is exactly the kind of thing that rots silently. v2.5.2
    fixed the action's file encoding and the workflow still pointed at v2.5.0,
    so callers would have received the broken one.
    """
    version = json.loads((root / "package.json").read_text(encoding="utf-8"))["version"]
    data = _load(root / WORKFLOW_DIR / "readiness-gate.yml")

    pins = [
        step["uses"]
        for step in data["jobs"]["gate"]["steps"]
        if isinstance(step.get("uses"), str) and "readiness-gate" in step["uses"]
    ]
    assert pins, "readiness-gate.yml no longer calls the readiness-gate action"
    stale = [pin for pin in pins if not pin.endswith(f"@v{version}")]
    assert not stale, (
        f"package.json is {version} but readiness-gate.yml pins {stale}; "
        f"callers would get the old action"
    )



def test_no_workflow_swallows_a_failure(root):
    """`cmd || true` turns every failure of cmd green, including the real ones.

    Deliberate status capture (`set +e` ... `status=$?` ... `exit "$status"`)
    is fine; this only bans the unconditional mask.
    """
    import re
    offenders = []
    for path in sorted((root / ".github").rglob("*.yml")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"\|\|\s*(true|:)\s*$", code) or "continue-on-error: true" in code:
                offenders.append(f"{path.relative_to(root)}:{n}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


def test_default_ci_replays_recorded_behaviour(root):
    """Behaviour evidence must be judged on every push, not only weekly."""
    data = _load(root / WORKFLOW_DIR / "ci.yml")
    job = data["jobs"]["behavior-replay"]
    script = "\n".join(s.get("run", "") for s in job["steps"])
    assert "--backend replay" in script
    assert "--require-manifest" in script
    assert "REQUIRE_BEHAVIOR_EVIDENCE" in job["env"]


def test_weekly_regression_records_what_it_ran(root):
    data = _load(root / WORKFLOW_DIR / "behavioral-regression.yml")
    steps = data["jobs"]["run"]["steps"]
    assert any("--record tests/recordings" in s.get("run", "") for s in steps)
    assert any(s.get("with", {}).get("name") == "behavior-recordings" for s in steps)
