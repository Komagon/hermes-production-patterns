"""hpp doctor — required checks fail, optional ones do not.

CI used to run `cli/hpp doctor || true` because a missing hermes CLI (normal on
a CI runner) made doctor exit 1. `|| true` then also hid the checks that do
matter. The split below is what lets CI drop it.
"""

import os
import shutil
import subprocess
import sys


def _doctor(hpp, tmp_path, *args):
    env = dict(os.environ)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir(exist_ok=True)
    env["PATH"] = str(empty_bin)          # no hermes, no git
    env["HOME"] = str(tmp_path)           # no ~/.hermes/skills
    env["USERPROFILE"] = str(tmp_path)    # Path.home() on Windows
    proc = subprocess.run([sys.executable, str(hpp), "doctor", *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)
    return proc.returncode, proc.stdout + proc.stderr


def test_missing_optional_tools_do_not_fail(root, tmp_path):
    code, out = _doctor(root / "cli" / "hpp.py", tmp_path)
    assert code == 0, out
    assert "– hermes CLI" in out
    assert "doctor: PASS" in out and "optional missing" in out


def test_strict_makes_optional_checks_required(root, tmp_path):
    code, out = _doctor(root / "cli" / "hpp.py", tmp_path, "--strict")
    assert code == 1, out
    assert "✗ hermes CLI" in out
    assert "doctor: FAIL" in out


def test_a_broken_checkout_still_fails(root, tmp_path):
    """The check `|| true` used to hide: hpp running outside its repo."""
    fake = tmp_path / "fake-repo"
    (fake / "cli").mkdir(parents=True)
    shutil.copy(root / "cli" / "hpp.py", fake / "cli" / "hpp.py")
    code, out = _doctor(fake / "cli" / "hpp.py", tmp_path)
    assert code == 1, out
    assert "✗ HPP repo" in out
