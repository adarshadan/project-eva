"""Unit tests for world_sensor."""
import json
import pytest

import desktop_control as dc
import pyautogui
import world_sensor


class FakeProbes:
    def __init__(self):
        self.cursor_pos = (200, 300)
        self.title = "notes.txt - Notepad"
        self.rect = (100, 100, 900, 700)
        self.fg_hwnd = 1
        self.screen_size = (1920, 1080)
        self.eva = (900, 700, 1000, 1080)
        self.idle = 2.4
        self.keys = 0.0
        self.windows_list = [(1, "notes.txt - Notepad", (100, 100, 900, 700))]
        self.ground_y = 1040
        self.hidden_ids = set()

    def cursor(self):
        return self.cursor_pos

    def foreground(self):
        return {"title": self.title, "rect": self.rect, "hwnd": self.fg_hwnd}

    def screen(self):
        return self.screen_size

    def eva_rect(self):
        return self.eva

    def idle_seconds(self):
        return self.idle

    def typing_rate(self):
        return self.keys

    def windows(self):
        return list(self.windows_list)

    def ground(self):
        return self.ground_y

    def hidden(self, hwnd):
        return hwnd in self.hidden_ids


def test_kind_comes_from_the_probe_never_from_the_title():
    """2026-12-15: no list of app names; Windows' signals (win_signals.kind_of) say what a window is."""
    probes = FakeProbes()
    sensor = world_sensor.WorldSensor(probes, clock=lambda: 100.0)
    assert sensor.sample()["window"]["kind"] == "other"          # no kind probe: nothing guessed from "Notepad"
    probes.kind = lambda hwnd: {1: "editor"}.get(hwnd, "other")
    assert sensor.sample()["window"]["kind"] == "editor"
    probes.kind = lambda hwnd: "made-up"
    assert sensor.sample()["window"]["kind"] == "other"          # only known kinds
    assert not hasattr(world_sensor, "classify_title")


def test_sample_shape_and_values():
    probes = FakeProbes()
    probes.title = "x" * 120 + " - Notepad"
    sensor = world_sensor.WorldSensor(probes, clock=lambda: 100.0)
    w = sensor.sample()

    assert set(w) == {
        "t", "cursor", "speed", "window", "keys", "idle", "full",
        "new", "screen", "eva", "focus", "windows", "ground",
    }
    assert set(w["window"]) == {"rect", "kind", "title"}
    assert isinstance(w["t"], float)
    assert isinstance(w["speed"], float) and 0.0 <= w["speed"] <= 5000.0
    assert isinstance(w["keys"], float) and w["keys"] >= 0.0
    assert isinstance(w["idle"], float) and w["idle"] >= 0.0
    assert isinstance(w["full"], bool) and isinstance(w["focus"], bool)
    assert w["cursor"] == [200, 300]
    assert w["screen"] == [1920, 1080]
    assert w["eva"] == [900, 700, 1000, 1080]
    assert w["window"]["rect"] == [100, 100, 900, 700]
    assert len(w["window"]["title"]) == 80
    assert w["ground"] == 1040
    assert w["new"] is None


def test_cursor_speed_and_clamp():
    probes = FakeProbes()
    clock = {"t": 10.0}
    sensor = world_sensor.WorldSensor(probes, clock=lambda: clock["t"])
    assert sensor.sample()["speed"] == 0.0

    clock["t"] = 10.5
    probes.cursor_pos = (500, 700)  # distance = 500 px over 0.5 s => 1000 px/s
    assert sensor.sample()["speed"] == pytest.approx(1000.0)

    clock["t"] = 10.51
    probes.cursor_pos = (1900, 1000)
    assert sensor.sample()["speed"] == 5000.0


def test_focus_modes():
    probes = FakeProbes()
    clock = {"t": 100.0}
    sensor = world_sensor.WorldSensor(probes, clock=lambda: clock["t"])

    probes.title = "Weekly sync"
    probes.kind = lambda hwnd: "call"                              # the app is using the microphone
    w = sensor.sample()
    assert w["window"]["kind"] == "call" and w["focus"] is True

    # Full-screen triggers focus.
    probes.kind = lambda hwnd: "editor"
    probes.title, probes.rect = "notes.txt - Notepad", (0, 0, 1920, 1080)
    w = sensor.sample()
    assert w["full"] is True and w["focus"] is True

    # Maximised stops at taskbar: NOT full-screen and NOT focus.
    probes.rect = (0, 0, 1920, 1032)
    w = sensor.sample()
    assert w["full"] is False and w["focus"] is False

    # Fast typing triggers focus; ordinary typing does not.
    probes.rect, probes.keys = (100, 100, 900, 700), 130
    assert sensor.sample()["focus"] is True
    probes.keys = 60
    assert sensor.sample()["focus"] is False


def test_new_window_and_notification_lifecycle():
    probes = FakeProbes()
    clock = {"t": 200.0}
    sensor = world_sensor.WorldSensor(probes, clock=lambda: clock["t"])

    assert sensor.sample()["new"] is None

    clock["t"] += 0.5
    probes.windows_list.append((2, "Toast", (10, 10, 410, 210)))
    w = sensor.sample()
    assert w["new"] == {"rect": [10, 10, 410, 210], "at": 200.5, "kind": "notification"}

    clock["t"] += 0.5
    probes.windows_list.append((3, "Big", (500, 100, 1500, 900)))
    w = sensor.sample()
    assert w["new"] == {"rect": [500, 100, 1500, 900], "at": 201.0, "kind": "window"}

    # Expires after NEW_TTL (3.0 s).
    clock["t"] += 3.5
    assert sensor.sample()["new"] is None


def test_windows_affordance_filtering_sorting_and_privacy():
    probes = FakeProbes()
    probes.windows_list = [
        (1, "Budget SECRET.xlsx - Excel", (50, 50, 900, 700)),
        (2, "Zoom Meeting", (1000, 100, 1800, 800)),
        (3, "tiny", (10, 10, 60, 40)),
        (4, "minimised", (-32000, -32000, -31800, -31880)),
        (5, "Program Manager", (0, 0, 1920, 1080)),
        (6, "Mail - Chrome", (100, 600, 700, 1000)),
        (7, "hidden one", (300, 300, 900, 900)),
    ] + [(20 + i, f"w{i}", (i * 10, 100, i * 10 + 400, 500)) for i in range(12)]
    probes.title = "Zoom Meeting"
    probes.rect = (1000, 100, 1800, 800)
    probes.fg_hwnd = 2
    probes.hidden_ids = {7}

    clock = {"t": 10.0}
    sensor = world_sensor.WorldSensor(probes, clock=lambda: clock["t"])
    s = sensor.sample()
    wins = s["windows"]

    assert 1 <= len(wins) <= world_sensor.WorldSensor.MAX_WINDOWS
    assert wins[0]["id"] == 2 and wins[0]["active"] is True
    assert sum(1 for w in wins if w["active"]) == 1
    ids = {w["id"] for w in wins}
    assert not ({3, 4, 5, 7} & ids)
    assert all(set(w) == {"id", "rect", "kind", "z", "active"} for w in wins)

    blob = json.dumps(wins)
    assert "SECRET" not in blob and "Budget" not in blob and "Zoom" not in blob

    areas = [(w["rect"][2] - w["rect"][0]) * (w["rect"][3] - w["rect"][1]) for w in wins[1:]]
    assert areas == sorted(areas, reverse=True)

    # An active full-screen window IS kept in the list so the guard knows about it.
    clock["t"] += 1.0
    probes.title = "Program Manager"
    probes.rect = (0, 0, 1920, 1080)
    probes.fg_hwnd = 5
    wins = sensor.sample()["windows"]
    assert wins[0]["id"] == 5 and wins[0]["active"] is True


def test_sample_never_acts_and_handles_probe_errors(monkeypatch):
    def _forbidden(*a, **k):
        raise AssertionError("world_sensor must never act on a window")

    for mod, attr in (
        (dc, "focus_window"),
        (dc, "type_text"),
        (dc, "click_coords"),
        (pyautogui, "click"),
    ):
        monkeypatch.setattr(mod, attr, _forbidden, raising=False)

    class BrokenProbes:
        def cursor(self): raise RuntimeError("no cursor")
        def foreground(self): raise RuntimeError("no fg")
        def screen(self): raise RuntimeError("no screen")
        def eva_rect(self): return None
        def idle_seconds(self): raise RuntimeError("no idle")
        def typing_rate(self): raise RuntimeError("no keys")
        def windows(self): raise RuntimeError("no windows")
        def ground(self): raise RuntimeError("no ground")

    w = world_sensor.WorldSensor(BrokenProbes(), clock=lambda: 300.0).sample()
    assert w["cursor"] == [0, 0]
    assert w["screen"] == [0, 0]
    assert w["eva"] == [0, 0, 0, 0]
    assert w["window"] == {"rect": None, "kind": "other", "title": ""}
    assert w["ground"] is None
    assert w["windows"] == []
