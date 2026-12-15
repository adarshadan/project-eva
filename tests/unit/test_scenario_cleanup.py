"""The scenario runner removes only what appeared during a scenario (tools/scenarios/cleanup.py)."""
import os

import pytest

pytest.importorskip("psutil")
from tools.scenarios import cleanup  # noqa: E402


def test_only_what_appeared_during_the_scenario_is_removed(tmp_path, monkeypatch):
    old = tmp_path / "theirs.txt"
    old.write_text("the person's file")
    wins = {"now": {1: (10, "Their editor")}}
    monkeypatch.setattr(cleanup, "_windows", lambda: dict(wins["now"]))
    binned = []
    monkeypatch.setattr(cleanup, "to_recycle_bin", lambda p: binned.append(p) or os.remove(p) or True
                        if os.path.isfile(p) else binned.append(p) or True)
    closed = []
    t = cleanup.Tidy(folders=[str(tmp_path)], close_browser=lambda: closed.append("browser"))
    t.begin()
    (tmp_path / "eva-made.txt").write_text("made by the scenario")
    wins["now"] = {1: (10, "Their editor")}
    done, left = t.end()
    assert binned == [str(tmp_path / "eva-made.txt")] and old.exists()
    assert closed == ["browser"] and not left
    assert any("Recycle Bin" in d for d in done)


def test_a_window_still_open_after_cleanup_is_reported(tmp_path, monkeypatch):
    import desktop_control as dc
    seq = iter([{}, {7: (os.getpid(), "Leftover dialog")}, {7: (os.getpid(), "Leftover dialog")}])
    monkeypatch.setattr(cleanup, "_windows", lambda: next(seq))
    monkeypatch.setattr(dc, "close_window", lambda h, force=False: {"ok": False, "error": "refused"})
    t = cleanup.Tidy(folders=[str(tmp_path)])
    t.begin()
    t.t0 += 10 ** 6            # this test's own process is "older" than the scenario: never ended, only its window
    done, left = t.end()
    assert "could not close 'Leftover dialog'" in left and "still open: 'Leftover dialog'" in left
