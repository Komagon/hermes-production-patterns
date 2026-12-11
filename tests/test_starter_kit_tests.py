"""Starter-kit tests must run in CI, not only on a user's machine.

pytest.ini collects `tests/` only, so the kits' own test files would otherwise
never execute here. They are run in a subprocess, exactly as a user would after
`hpp init` (`python -m pytest tests/...` from the kit), so a kit test that only
passes because of this repo's conftest cannot sneak through.
"""

import subprocess
import sys

import pytest

KIT_TESTS = [
    ("cron-production", "tests/test_budget_guard.py"),
    ("cron-production", "tests/test_idempotency.py"),
    ("maker-checker", "tests/test_handoff.py"),
]


@pytest.mark.parametrize("kit,test", KIT_TESTS, ids=[f"{k}::{t}" for k, t in KIT_TESTS])
def test_kit_tests_pass(root, kit, test):
    kit_dir = root / "starter-kits" / kit
    assert (kit_dir / test).is_file()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", test, "-q", "-p", "no:cacheprovider"],
        cwd=str(kit_dir), capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
