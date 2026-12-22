"""2026-12-22, 15:22-15:25: "Eva, please scroll down, you are not scrolling." A notch was sent as 1 of 120, "delivered" was
taken for done, a repeat waited two minutes on a closed pop-up, and then said "you switched to another window"."""
import logging
import time
import types

import pytest

import activities as act
import config
import desktop_control as dc
import loops
import perception
from core import plain as pl
from core.agent import Agent


@pytest.fixture
def page(monkeypatch):
    """A page of `room` notches; the picture is its position."""
    p = types.SimpleNamespace(at=0, room=40, sent=[], looks=True)

    def wheel(units):
        p.sent.append(units)
        p.at = max(0, min(p.room, p.at - units / perception.WHEEL_NOTCH))
    monkeypatch.setattr(dc.pyautogui, "scroll", wheel, raising=False)
    monkeypatch.setattr(dc.pyautogui, "moveTo", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(dc.pyautogui, "size", lambda: (1920, 1080), raising=False)
    monkeypatch.setattr(dc.time, "sleep", lambda s: None)
    monkeypatch.setattr(dc, "_foreground_handle", lambda: (5, "Page"))
    monkeypatch.setattr(dc, "_clear_point", lambda x, y: None)
    monkeypatch.setattr(perception, "window_client_rect", lambda h: (0, 0, 800, 600))
    monkeypatch.setattr(dc, "screen_small", lambda: p.at if p.looks else None)
    monkeypatch.setattr(dc, "screen_moved", lambda a, b: a != b)
    return p


def test_a_notch_is_a_notch(page, monkeypatch):
    monkeypatch.setattr(perception, "WHEEL_NOTCH", 120)
    r = dc.scroll(-5)
    assert page.sent == [-600] and page.at == 5 and r["verified"] and r["screen_changed"]
    dc.scroll(-600)                                  # wheel units, as some models give them
    assert page.sent[-1] == -600
    sent = []
    hands = perception.Hands.__new__(perception.Hands)
    import threading
    hands._lock = threading.Lock()
    hands._pg = types.SimpleNamespace(position=lambda: (0, 0), moveTo=lambda *a: None, scroll=sent.append)
    hands.wheel(-3, 5, 5)
    assert sent == [-360]


def test_a_page_that_does_not_move_is_said_so(page):
    page.at = page.room
    r = dc.scroll(-5)
    assert not r["verified"] and r["screen_changed"] is False and "nothing moved" in r["note"]
    page.looks = False
    assert "screen_changed" not in dc.scroll(-5)


def test_to_the_bottom_in_one_call(page):
    r = dc.scroll(to="bottom")
    assert page.at == page.room and r["verified"] and r["reached"] == "bottom"
    assert dc.scroll(to="bottom")["screen_changed"] is False, "already there"
    dc.scroll(to="top")
    assert page.at == 0


def _run(job, **k):
    done = []
    m = act.Manager(on_end=done.append, **k)
    m.start(job)
    for _ in range(100):
        if done:
            return done[0]
        time.sleep(0.05)
    raise AssertionError("it never ended")


class _Hands:
    def wheel(self, *a, **k):
        pass


def test_a_repeat_never_blames_the_person_and_does_not_wait_long(monkeypatch):
    job = lambda: loops.LoopActivity({"kind": "scroll"}, every=0.05, window=7, hands=_Hands(), rect_of=lambda w: None)
    a = _run(job(), foreground=lambda: 9, exists=lambda w: False)
    assert "closed" in a.result and "you" not in a.result.split()
    monkeypatch.setattr(act, "PAUSE_MAX_SECONDS", 0.2)
    a = _run(job(), foreground=lambda: 9, exists=lambda w: True)
    assert "no longer in front" in a.result and "you" not in a.result.split()


def test_keep_scrolling_stops_when_nothing_moves():
    import numpy as np
    still = np.zeros((10, 10, 3), np.uint8)
    a = _run(loops.LoopActivity({"kind": "scroll"}, every=0.05, window=7, hands=_Hands(), rect_of=lambda w: (0, 0, 800, 600),
                                grab=lambda r: still), foreground=lambda: 7)
    assert a.outcome == "failed" and "nothing moves" in a.result


def test_a_blind_step_carries_evidence(monkeypatch):
    monkeypatch.setattr(dc, "screen_small", lambda: 1)
    monkeypatch.setattr(dc, "screen_moved", lambda a, b: a != b)
    sent = {"ok": True, "delivered": True, "verified": False}
    assert Agent._with_evidence(1, sent)["screen_changed"] is False and "may not have worked" in Agent._with_evidence(1, sent)["note"]
    assert Agent._with_evidence(0, sent) == {**sent, "screen_changed": True}
    assert Agent._with_evidence(None, sent) is sent
    checked = {"ok": True, "delivered": True, "verified": True}
    assert Agent._with_evidence(1, checked) is checked


@pytest.mark.parametrize("raw,shown", [
    ("I couldn't open Brave: [WinError 2] The system cannot find the file specified", "I couldn't open Brave."),
    ("it went wrong: name 're' is not defined", "it went wrong."),
    ("The last step failed (browser_act failed: ValueError)", "The last step failed."),
    ("Error code: 410 - {'type': 'about:blank'}", "Something didn't work there."),
    ("reached the end after 12 times", "reached the end after 12 times"),
    ("Your Downloads folder has 203 files older than a month (1.3 GB).", "Your Downloads folder has 203 files older than a month (1.3 GB)."),
    ("not finished after 15 steps", "not finished after 15 steps")])
def test_no_error_text_reaches_the_person(raw, shown):
    assert pl.plain(raw) == shown


def test_the_black_window_is_quiet_and_the_file_is_not(monkeypatch):
    import logger
    f = logger._Console()
    rec = lambda name, level: logging.LogRecord(name, level, "", 0, "x", (), None)
    monkeypatch.delenv("EVA_CONSOLE", raising=False)
    monkeypatch.setattr(config, "CONSOLE_DETAILS", False)
    assert f.filter(rec("core.runtime", logging.INFO)) and not f.filter(rec("core.runtime", logging.ERROR))
    assert not f.filter(rec("httpx2", logging.INFO)) and not f.filter(rec("__main__", logging.WARNING))
    monkeypatch.setattr(config, "CONSOLE_DETAILS", True)
    assert f.filter(rec("httpx2", logging.ERROR))
