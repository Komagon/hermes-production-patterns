"""Idempotency: running the same batch twice must do the work once.

Replaces the old version of this file, which built a dict, appended a key to it
and asserted the key was there — it never touched STATE.md or any project code,
so it could not fail. Every test below goes through scripts/idempotency.py and
a real STATE.md on disk.

Run: python -m pytest tests/test_idempotency.py
"""

import shutil
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "scripts"))
import idempotency as idem  # noqa: E402


@pytest.fixture
def state(tmp_path):
    """A copy of the STATE.md this kit ships — the template users start from."""
    p = tmp_path / "STATE.md"
    shutil.copy(KIT / "STATE.md", p)
    return p


def test_shipped_template_has_no_keys(state):
    assert idem.read_keys(state.read_text(encoding="utf-8")) == set()


def test_rerun_of_the_same_batch_is_skipped(state):
    calls = []
    assert idem.run_once(state, "fetch", "2026-12-11-001", lambda: calls.append(1)) == "done"
    assert idem.run_once(state, "fetch", "2026-12-11-001", lambda: calls.append(1)) == "skipped"
    assert calls == [1]


def test_rerun_survives_a_process_restart(state):
    """The key is on disk, not in memory: a fresh read still sees it."""
    idem.record(state, "fetch", "b1", date="2026-12-11")
    text = state.read_text(encoding="utf-8")
    assert ("fetch", "b1") in idem.read_keys(text)
    assert "- 2026-12-11: fetch: b1" in text


def test_failed_batch_is_not_marked_done(state):
    def boom():
        raise RuntimeError("upstream 504")

    with pytest.raises(RuntimeError):
        idem.run_once(state, "fetch", "b2", boom)
    assert not idem.seen(state, "fetch", "b2")
    assert idem.run_once(state, "fetch", "b2", lambda: None) == "done"


def test_same_key_different_step_is_a_different_unit(state):
    idem.record(state, "fetch", "b3")
    assert not idem.seen(state, "summarize", "b3")


def test_record_twice_writes_one_line(state):
    assert idem.record(state, "fetch", "b4", date="2026-12-11") is True
    assert idem.record(state, "fetch", "b4", date="2026-12-12") is False
    assert state.read_text(encoding="utf-8").count(": fetch: b4") == 1


def test_record_leaves_the_rest_of_state_untouched(state):
    before = state.read_text(encoding="utf-8")
    idem.record(state, "fetch", "b5", date="2026-12-11")
    after = state.read_text(encoding="utf-8")
    added = [l for l in after.splitlines() if l not in before.splitlines()]
    assert added == ["- 2026-12-11: fetch: b5"]
    assert after.index("## Idempotency Keys") < after.index("b5") < after.index("## Progress")


def test_crlf_state_stays_crlf(tmp_path):
    p = tmp_path / "STATE.md"
    p.write_bytes(b"# STATE\r\n\r\n## Idempotency Keys\r\n\r\n## Progress\r\n- x\r\n")
    idem.record(p, "fetch", "b6", date="2026-12-11")
    raw = p.read_bytes()
    assert b"- 2026-12-11: fetch: b6\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")


@pytest.mark.parametrize("bad", ["", "a b", "x:y", "../etc", "k" * 65])
def test_keys_that_would_break_the_state_format_are_rejected(state, bad):
    with pytest.raises(idem.IdempotencyError):
        idem.record(state, "fetch", bad)


def test_missing_section_is_an_error_not_a_silent_new(tmp_path):
    p = tmp_path / "STATE.md"
    p.write_text("# STATE\n\n## Progress\n", encoding="utf-8")
    with pytest.raises(idem.IdempotencyError):
        idem.seen(p, "fetch", "b7")


def test_cli_exit_codes(state, capsys):
    base = ["--state", str(state), "--step", "fetch", "--key", "b8"]
    assert idem.main(["check"] + base) == idem.NEW
    assert idem.main(["record"] + base) == 0
    assert idem.main(["check"] + base) == idem.SEEN
    assert idem.main(["record", "--state", str(state), "--step", "fetch", "--key", "a b"]) == 2
    capsys.readouterr()



# ---------------------------------------------------------------------------
# retention: STATE.md keeps a window, the archive keeps dedup
# ---------------------------------------------------------------------------

def _keys_in_state(state):
    return idem.read_keys(state.read_text(encoding="utf-8"))


def test_prune_moves_old_keys_and_keeps_recent_ones(state):
    idem.record(state, "fetch", "old1", date="2026-10-01")
    idem.record(state, "fetch", "old2", date="2026-11-01")
    idem.record(state, "fetch", "new1", date="2026-12-10")
    assert idem.prune(state, keep_days=30, today="2026-12-11") == 2
    assert _keys_in_state(state) == {("fetch", "new1")}
    archive = idem.archive_path(state).read_text(encoding="utf-8")
    assert "- 2026-10-01: fetch: old1" in archive and "old2" in archive


def test_pruned_batch_is_still_skipped(state):
    """The whole point: shrinking the prompt must not re-open old batches."""
    calls = []
    idem.run_once(state, "fetch", "b-old", lambda: calls.append(1))
    text = state.read_text(encoding="utf-8")
    state.write_text(text.replace(text[text.index("- 20"):text.index("- 20") + 12],
                                  "- 2026-01-01"), encoding="utf-8")
    idem.prune(state, keep_days=30, today="2026-12-11")
    assert ("fetch", "b-old") not in _keys_in_state(state)
    assert idem.run_once(state, "fetch", "b-old", lambda: calls.append(1)) == "skipped"
    assert idem.record(state, "fetch", "b-old") is False
    assert calls == [1]


def test_prune_leaves_everything_else_untouched(state):
    idem.record(state, "fetch", "old", date="2026-01-01")
    before = state.read_text(encoding="utf-8")
    idem.prune(state, keep_days=30, today="2026-12-11")
    after = state.read_text(encoding="utf-8")
    assert after == before.replace("- 2026-01-01: fetch: old\n", "")


def test_prune_is_idempotent_and_archive_has_no_duplicates(state):
    idem.record(state, "fetch", "old", date="2026-01-01")
    assert idem.prune(state, keep_days=30, today="2026-12-11") == 1
    assert idem.prune(state, keep_days=30, today="2026-12-11") == 0
    assert idem.archive_path(state).read_text(encoding="utf-8").count("fetch: old") == 1


def test_crash_between_archive_and_rewrite_loses_nothing(state):
    """Archive-first ordering: a key may end up in both places, never in neither."""
    idem.record(state, "fetch", "k", date="2026-01-01")
    idem.archive_path(state).write_text("- 2026-01-01: fetch: k\n", encoding="utf-8")
    assert idem.seen(state, "fetch", "k")
    assert idem.prune(state, keep_days=30, today="2026-12-11") == 1
    assert idem.archive_path(state).read_text(encoding="utf-8").count("fetch: k") == 1
    assert idem.seen(state, "fetch", "k")


def test_prune_without_old_keys_writes_nothing(state):
    idem.record(state, "fetch", "new", date="2026-12-10")
    before = state.read_bytes()
    assert idem.prune(state, keep_days=30, today="2026-12-11") == 0
    assert state.read_bytes() == before
    assert not idem.archive_path(state).exists()


def test_prune_keeps_crlf(tmp_path):
    p = tmp_path / "STATE.md"
    p.write_bytes(b"# S\r\n\r\n## Idempotency Keys\r\n- 2026-01-01: fetch: a\r\n"
                  b"- 2026-12-10: fetch: b\r\n\r\n## Progress\r\n")
    idem.prune(p, keep_days=30, today="2026-12-11")
    raw = p.read_bytes()
    assert b"fetch: a" not in raw and b"- 2026-12-10: fetch: b\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")


@pytest.mark.parametrize("bad", [0, -1])
def test_keep_days_must_be_positive(state, bad):
    with pytest.raises(idem.IdempotencyError):
        idem.prune(state, keep_days=bad)


def test_prune_cli(state, capsys):
    idem.record(state, "fetch", "old", date="2026-01-01")
    assert idem.main(["prune", "--state", str(state), "--keep-days", "30",
                      "--today", "2026-12-11"]) == 0
    assert idem.main(["check", "--state", str(state), "--step", "fetch",
                      "--key", "old"]) == idem.SEEN
    capsys.readouterr()
