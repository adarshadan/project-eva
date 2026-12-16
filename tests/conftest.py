"""Shared pytest bootstrap: repo root on sys.path and desktop-package stand-ins."""
import os
import sys
import tempfile
import types

# Test runs must not write into the real eva.log.
os.environ.setdefault("EVA_LOG_PATH", os.path.join(tempfile.gettempdir(), "eva-checks.log"))

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _stub_third_party():
    for n in ("pyautogui", "pygetwindow", "mss", "playwright", "playwright.sync_api",
              "openai", "pywinauto", "pynput", "pynput.mouse", "edge_tts", "playsound",
              "speech_recognition", "pyperclip", "screeninfo", "PIL", "PIL.Image",
              "requests", "PySide6", "pynput.keyboard", "edge_tts.communicate", "edge_tts.constants"):
        sys.modules.setdefault(n, types.ModuleType(n))
    et = sys.modules["edge_tts"]
    et.communicate, et.constants = sys.modules["edge_tts.communicate"], sys.modules["edge_tts.constants"]
    et.constants.TRUSTED_CLIENT_TOKEN = "TOKEN"
    if not hasattr(et.communicate, "WSS_URL"):
        et.communicate.WSS_URL = "wss://speech.platform.bing.com/x/edge/v1?TrustedClientToken=TOKEN"
    sys.modules["pynput"].mouse = sys.modules["pynput.mouse"]
    sys.modules["pynput"].keyboard = sys.modules["pynput.keyboard"]
    sys.modules["playwright.sync_api"].sync_playwright = lambda: None
    sys.modules["openai"].OpenAI = lambda **k: None
    for _e in ("APIError", "RateLimitError", "APITimeoutError", "APIConnectionError"):
        if not hasattr(sys.modules["openai"], _e):
            setattr(sys.modules["openai"], _e, type(_e, (Exception,), {}))
    sys.modules["playsound"].playsound = lambda p: None
    sys.modules["requests"].post = lambda *a, **k: None
    sys.modules["pyautogui"].FAILSAFE = True
    sys.modules["pyautogui"].size = lambda: (1920, 1080)
    sys.modules["speech_recognition"].Recognizer = type("R", (), {})
    for e in ("UnknownValueError", "RequestError", "WaitTimeoutError"):
        setattr(sys.modules["speech_recognition"], e, type(e, (Exception,), {}))


_stub_third_party()


# ---- the step gate in tests ---------------------------------------------------------------------------------
# Eva's operator refuses an action whose step record has no "why" (core/executor.py). The scripted models in
# these tests are scripts, not reasoners: unless a test is marked strict_records, their actions get a stated
# reason so the tests exercise what they were written for. Unit tests never read the real windows or clipboard.
import pytest  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "strict_records: the scripted model's actions are NOT given a default why")


@pytest.fixture(autouse=True)
def _step_gate_for_scripts(request, monkeypatch):
    try:
        from core import belief, operator as op
    except Exception:
        yield
        return
    monkeypatch.setattr(belief, "_read_windows", lambda: {})
    monkeypatch.setattr(belief, "_read_desktop", lambda: belief.desk.Desktop())
    monkeypatch.setattr(belief, "_read_clipboard", lambda: None)
    monkeypatch.setattr(belief, "_read_foreground", lambda: None)
    monkeypatch.setattr("core.score.scores_path", lambda: "")
    monkeypatch.setitem(op._VISION_OUT, "until", 0.0)             # the session-wide vision cut-off, per test
    if request.node.get_closest_marker("strict_records") is None:
        one, many = op.parse_action, op.parse_actions

        def _why(a):
            if isinstance(a, dict) and a.get("action") and not a.get("why"):
                a["why"] = "scripted test step"
            return a

        monkeypatch.setattr(op, "parse_action", lambda raw: _why(one(raw)))
        monkeypatch.setattr(op, "parse_actions", lambda raw, b=op.BATCH_MAX: (lambda e: (e[0], [_why(x) for x in e[1]]))(many(raw, b)))
    yield
