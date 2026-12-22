"""2026-12-22 14:07: "open the Claude desktop" started the command-line tool inside Eva's own command window; asked to
close it, she closed the window she runs in. "Suddenly she crashed"."""
import subprocess
import types

import pytest

import app_resolver as ar
import desktop_control as dc


def _exe(path, subsystem):
    b = bytearray(400)
    b[:2], b[60] = b"MZ", 128
    b[128:132], b[128 + 92] = b"PE\0\0", subsystem
    path.write_bytes(b)
    return str(path)


def test_the_app_comes_before_a_command_line_tool_of_the_same_name(monkeypatch, tmp_path):
    tool = _exe(tmp_path / "claude.exe", 3)
    monkeypatch.setattr(ar.shutil, "which", lambda n: tool)
    monkeypatch.setattr(ar, "_start_menu_shortcuts", lambda: [("Claude Notes", "n.lnk")])
    monkeypatch.setattr(ar, "_store_apps", lambda: [("Claude", "Claude_x!App")])
    assert ar.resolve("claude") == {"kind": "appid", "target": "Claude_x!App", "via": "installed app (Claude)"}
    monkeypatch.setattr(ar, "_store_apps", lambda: [])
    assert ar.resolve("claude")["target"] == tool, "no such app: the tool"
    monkeypatch.setattr(ar, "_store_apps", lambda: 1 / 0)
    monkeypatch.setattr(ar.shutil, "which", lambda n: _exe(tmp_path / "w.exe", 2))
    assert ar.resolve("w")["via"] == "PATH", "a program with a window of its own is not looked up twice"


def test_a_command_line_program_gets_its_own_window(monkeypatch):
    seen = {}
    monkeypatch.setattr(ar.subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
    monkeypatch.setattr(ar.subprocess, "Popen", lambda a, **k: seen.update(k))
    ar.start({"kind": "path", "target": "C:\\x\\claude.exe"})
    assert seen["creationflags"] == 16
    assert subprocess is ar.subprocess


@pytest.mark.parametrize("console,classes,hers", [
    ((7, "ConsoleWindowClass", 7), {}, {7}),                                              # the plain command window
    ((7, "PseudoConsoleWindow", 50), {60: "CASCADIA_HOSTING_WINDOW_CLASS"}, {7, 50}),     # Windows Terminal, owner known
    ((7, "PseudoConsoleWindow", 7), {60: "CASCADIA_HOSTING_WINDOW_CLASS"}, {7, 60}),      # owner not known
    ((0, "", 0), {60: "CASCADIA_HOSTING_WINDOW_CLASS"}, set())])                          # started without one
def test_which_window_she_runs_in(monkeypatch, console, classes, hers):
    monkeypatch.setattr(dc, "_console_windows", lambda: console)
    monkeypatch.setattr(dc, "_window_class", lambda h: classes.get(h, "Notepad"))
    assert {h for h in (0, 7, 50, 60, 70) if dc.holds_eva(h)} == hers


def test_she_does_not_close_it(monkeypatch):
    monkeypatch.setattr(dc, "is_own_window", lambda h: False)
    monkeypatch.setattr(dc, "holds_eva", lambda h: h == 50)
    r = dc.close_window(50)
    assert not r["ok"] and "end her" in r["error"]
    assert not dc.close_window(50, force=True)["ok"]
    sent = []
    monkeypatch.setattr(dc.pyautogui, "hotkey", lambda *k: sent.append(k), raising=False)
    for front, keys, goes in ((50, "ctrl+c", False), (50, "alt+f4", False), (50, "ctrl+a", True), (9, "ctrl+c", True)):
        monkeypatch.setattr(dc, "_foreground_handle", lambda f=front: (f, "x"))
        sent.clear()
        assert dc.send_hotkey(keys)["ok"] is goes and bool(sent) is goes, (front, keys)
    monkeypatch.setattr(dc.gw, "getAllWindows", lambda: [types.SimpleNamespace(_hWnd=50, title="cmd"),
                                                         types.SimpleNamespace(_hWnd=9, title="Notes")], raising=False)
    got = dc.list_windows()["windows"]
    assert got[0]["eva_runs_in_it"] and "eva_runs_in_it" not in got[1]
