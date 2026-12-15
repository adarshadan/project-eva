"""Eva -- what a window is doing, from Windows' own signals, never from its name.

2026-12-15 (the person: "it cannot be a fixed set of games or applications ... it has to be generic"):
the world sensor and her body used lists of names (YouTube, Netflix, Zoom, Steam, Notepad ...) to guess
what a window was. A list knows only the apps someone typed into it. Windows already knows, for every
app, the things those lists were guessing:

  call      the app is using the microphone right now (Windows' privacy record of microphone use)
  media     the app is playing sound right now (its audio session is active) -- a video, music, a call
  game      Windows itself recognised the program as a game (Game Bar's list, GameConfigStore)
  browser   the program is the person's default web browser (the http handler they chose)
  editor    the window's thread shows a text caret (the person is typing into something)

All reads, no writes; every lookup fails soft to "don't know" and is cached briefly, so the sensor can
call this for a dozen windows twice a second. Stdlib + psutil; pycaw (audio sessions) when installed.
"""
import os
import sys
import time

_CACHE = {}


def _cached(key, ttl, fn):
    hit = _CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        val = fn()
    except Exception:
        val = None
    _CACHE[key] = (now, val)
    return val


def _win():
    return sys.platform == "win32"


# ---- which program a window belongs to ---------------------------------------------------------------
def window_pid(hwnd):
    if not _win() or not hwnd:
        return None
    import ctypes
    pid = ctypes.c_ulong(0)
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
    return int(pid.value) or None


def window_exe(hwnd):
    """The full path of the program that owns the window, lower case, or ""."""
    def read():
        pid = window_pid(hwnd)
        if not pid:
            return ""
        import psutil
        return (psutil.Process(pid).exe() or "").lower()
    return _cached(("exe", int(hwnd or 0)), 10.0, read) or ""


# ---- the signals ---------------------------------------------------------------------------------------
def _reg_subkeys(root, path):
    import winreg
    out = []
    try:
        with winreg.OpenKey(root, path) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


def _reg_value(root, path, name):
    import winreg
    try:
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def mic_users():
    """Programs using the microphone right now: lower-case exe paths (desktop apps) and package names (Store
    apps). Windows records every microphone use for its privacy settings; "in use" = started, not stopped."""
    def read():
        if not _win():
            return set()
        import winreg
        base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
        out = set()
        for sub, prefix in ((base + r"\NonPackaged", True), (base, False)):
            for name in _reg_subkeys(winreg.HKEY_CURRENT_USER, sub):
                if not prefix and name == "NonPackaged":
                    continue
                start = _reg_value(winreg.HKEY_CURRENT_USER, sub + "\\" + name, "LastUsedTimeStart") or 0
                stop = _reg_value(winreg.HKEY_CURRENT_USER, sub + "\\" + name, "LastUsedTimeStop")
                if start and stop == 0:
                    out.add(name.replace("#", "\\").lower() if prefix else name.lower())
        return out
    return _cached("mic", 1.0, read) or set()


def sound_pids():
    """Processes whose audio session is playing right now (pycaw; empty when it is not installed)."""
    def read():
        if not _win():
            return set()
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        from pycaw.pycaw import AudioUtilities
        return {s.Process.pid for s in AudioUtilities.GetAllSessions() if s.Process and s.State == 1}
    return _cached("sound", 1.0, read) or set()


def known_games():
    """Programs Windows itself recognised as games (Game Bar), as lower-case exe paths."""
    def read():
        if not _win():
            return set()
        import winreg
        base = r"System\GameConfigStore\Children"
        out = set()
        for name in _reg_subkeys(winreg.HKEY_CURRENT_USER, base):
            p = _reg_value(winreg.HKEY_CURRENT_USER, base + "\\" + name, "MatchedExeFullPath")
            if p:
                out.add(str(p).lower())
        return out
    return _cached("games", 60.0, read) or set()


def default_browser_exe():
    """The exe name of the person's chosen web browser (the http handler), lower case, or ""."""
    def read():
        if not _win():
            return ""
        import re
        import winreg
        prog = _reg_value(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations"
                                                    r"\http\UserChoice", "ProgId")
        if not prog:
            return ""
        cmd = _reg_value(winreg.HKEY_CLASSES_ROOT, prog + r"\shell\open\command", "") or ""
        m = re.match(r'\s*"([^"]+)"|\s*(\S+)', str(cmd))
        path = (m.group(1) or m.group(2)) if m else ""
        return os.path.basename(path).lower()
    return _cached("browser", 60.0, read) or ""


def has_caret(hwnd):
    """True when the window's thread shows a text caret (something is being typed into)."""
    if not _win() or not hwnd:
        return False
    import ctypes
    from ctypes import wintypes

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]
    try:
        u = ctypes.windll.user32
        tid = u.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), None)
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        return bool(u.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndCaret)
    except Exception:
        return False


def playing(hwnd):
    """The window's program is playing sound right now (a video, music, a call)."""
    pid = window_pid(hwnd) if hwnd else None
    return bool(pid and pid in sound_pids())


def kind_of(hwnd):
    """A coarse kind for a window from Windows' signals: call, video (playing media), game, browser,
    editor or other. Checked in that order."""
    try:
        exe = window_exe(hwnd)
        if not exe:
            return "other"
        base = os.path.basename(exe)
        mic = mic_users()
        if exe in mic or any(base.split(".")[0] in m for m in mic if "\\" not in m):
            return "call"
        if playing(hwnd):
            return "video"
        if exe in known_games():
            return "game"
        if base and base == default_browser_exe():
            return "browser"
        if has_caret(hwnd):
            return "editor"
    except Exception:
        pass
    return "other"
