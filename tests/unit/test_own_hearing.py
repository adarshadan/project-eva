"""2026-12-22: "cloud desktop", "model game", "fodal": names are heard on this PC and put right, and spelling teaches."""
import types

import numpy as np
import pytest

import config
import stt_own
from core import hearing, llm, names
from core.runtime import Runtime


@pytest.fixture
def known(tmp_path):
    n = names.Names(path=str(tmp_path / "names.json"))
    n.load(["Claude", "Brave", "File Explorer", "Visual Studio Code", "Notepad"])
    n.written("Shall I open Wordle for you, or would you like the news?")
    return n


@pytest.mark.parametrize("heard,meant", [
    ("Okay, can you open the cloud desktop window?", "Okay, can you open the Claude desktop window?"),
    ("open up the waddle game and play it fairly", "open up the Wordle game and play it fairly"),
    ("play wardle", "play Wordle"),
    ("Waddle game.", "Wordle game."),
])
def test_a_name_said_where_a_name_belongs(known, heard, meant):
    text, changed = known.put_right(heard)
    assert text == meant and len(changed) == 1


@pytest.mark.parametrize("text", [
    "there is not a cloud in the sky", "upload it to the cloud", "open the window", "play a game", "can you make it wider",
    "close the door", "show me the code", "open notepad and write a list", "open Claude", "start again", "run the model",
    "open the file explorer", "play the game fairly", "go to the right side", "show me the weather", "find the cold drink"])
def test_ordinary_words_stay(known, text):
    assert known.put_right(text) == (text, [])


def test_spelling_teaches_the_name_and_the_mishearing(known, tmp_path):
    text, changed = known.put_right("model W. O. R. D. L. E.")
    assert text.startswith("Wordle") and changed == [("model", "Wordle")]
    assert known.put_right("open up the model game")[0] == "open up the Wordle game"
    assert known.put_right("which model are you")[0] == "which model are you"
    known.put_right("open zerodha z e r o d h a")
    again = names.Names(path=str(tmp_path / "names.json"))
    again.load()
    assert again.known("zerodha") == "Zerodha" and again.put_right("play the model game")[0] == "play the Wordle game"


def test_the_model_is_told_what_was_heard(monkeypatch, known):
    monkeypatch.setattr(names, "NAMES", known)
    out = hearing.annotate("open cloud desktop")
    assert out.startswith("open Claude desktop\n") and '"Claude" was heard as "cloud"' in out


def test_her_own_hearing(monkeypatch):
    monkeypatch.setattr(config, "STT_BACKEND", "own")
    monkeypatch.setattr(stt_own, "_state", {"model": None, "thread": None, "again_at": 0.0, "empty": 0})
    monkeypatch.setattr(stt_own, "_open", lambda: 1 / 0)
    assert stt_own.transcribe(b"\0\0" * 16000) is None, "not ready: another recogniser listens"
    got = []
    m = types.SimpleNamespace(recognize=lambda x, sample_rate: got.append((x.dtype, len(x), sample_rate)) or " Open Claude. ")
    stt_own._state["model"] = m
    assert stt_own.transcribe(b"\0\x40" * 16000) == "Open Claude." and got == [(np.dtype("float32"), 16000, 16000)]
    assert stt_own.transcribe(b"\0\0" * 100) == ""


def test_qwen_is_asked_in_words_it_knows():
    import providers
    assert [providers.effort("qwen/qwen4-35b-a3b", x) for x in ("low", "medium", "high")] == ["low", "high", "high"]
    assert providers.effort("nvidia/nemotron-3.5-super-vl-120b-a12b", "medium") == "medium"


def test_a_plan_in_json_is_an_answer_when_json_was_asked_for(monkeypatch):
    said = 'We need to resize the window. Use resize_window.\n{"window_handle": 5}'
    d = types.SimpleNamespace(content=said, tool_calls=None, reasoning_content=None)
    stream = [types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)])]
    c = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **k: iter(stream))))
    monkeypatch.setitem(llm._CLIENT, "c", c)
    assert llm._call_model([], "s", None)["content"] == said
    assert llm._call_model([], "s", [{"type": "function"}])["content"] == "", "a spoken reply is still guarded"


def test_closing_her_ends_the_task():
    import queue
    import threading
    r = Runtime.__new__(Runtime)
    r._stop, r._mode, r._q = threading.Event(), "voice", queue.Queue()
    assert not r.should_abort()
    r.close()
    assert r.should_abort() and r.stop_requested()
    r._stop.clear()
    assert r.should_abort(), "and nothing clears it"


def test_a_check_in_her_own_words_means_look():
    from core.judgement import CHECKS, Judgement
    j = Judgement()
    assert j.make_plan([{"do": "go back", "check": "The Storage page is visible again", "target": "Settings"}])["ok"]
    assert j.parts[0]["check"] == "seen" and j.parts[0]["text"] == "The Storage page is visible again"
    assert not j.make_plan([{"do": "go back", "check": "windowopen", "target": "x"}])["ok"] and "seen" in CHECKS


def _state_for(monkeypatch, says):
    monkeypatch.setattr(config, "STT_BACKEND", "own")
    m = types.SimpleNamespace(recognize=lambda x, sample_rate: says)
    monkeypatch.setattr(stt_own, "_state", {"model": m, "thread": None, "again_at": 0.0, "empty": 0})
    return m


def test_deaf_ears_are_found_out_and_replaced(monkeypatch):
    """2026-12-22 13:48: six phrases in a row heard as nothing, and nobody else was asked."""
    import speech_recognition as sr
    import voice
    _state_for(monkeypatch, "")
    monkeypatch.setattr(voice, "_other_ears", lambda r, a: "minimise the window")
    audio = types.SimpleNamespace(get_raw_data=lambda **k: b"\0\x40" * 16000)
    with pytest.raises(sr.UnknownValueError):
        voice.recognize(None, audio)
    assert voice.recognize(None, audio) == "minimise the window"
    assert not stt_own.ready() and voice.recognize(None, audio) == "minimise the window"


def test_real_silence_does_not_condemn_her_hearing(monkeypatch):
    import speech_recognition as sr
    import voice
    _state_for(monkeypatch, "")

    def nothing(r, a):
        raise sr.UnknownValueError()
    monkeypatch.setattr(voice, "_other_ears", nothing)
    audio = types.SimpleNamespace(get_raw_data=lambda **k: b"\0\0" * 16000)
    for _ in range(5):
        with pytest.raises(sr.UnknownValueError):
            voice.recognize(None, audio)
    assert stt_own.ready()


@pytest.mark.parametrize("says,used", [("", False), ("Good morning, please open the window.", True)])
def test_she_must_understand_herself_before_she_listens(monkeypatch, says, used):
    m = _state_for(monkeypatch, says)
    stt_own._state["model"] = None
    monkeypatch.setattr(stt_own, "_said_by_her", lambda text: np.zeros(16000, np.float32))
    stt_own._load(lambda: m)
    assert stt_own.ready() is used


def test_int8_is_exact_on_every_processor(monkeypatch, tmp_path):
    import sys
    asked = {}
    monkeypatch.setattr(stt_own, "_folder", lambda: str(tmp_path))
    (tmp_path / ".complete").write_text("x")
    monkeypatch.setitem(sys.modules, "onnx_asr", types.SimpleNamespace(load_model=lambda *a, **k: "m"))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(
        SessionOptions=lambda: types.SimpleNamespace(add_session_config_entry=asked.__setitem__)))
    assert stt_own._open() == "m" and asked == {"session.x64quantprecision": "1"}


def test_a_screen_step_does_not_wait_for_a_silent_model(monkeypatch):
    """2026-12-22 14:19-14:21: 88 seconds for one step."""
    import time
    from core import brain
    asked = []

    def create(model=None, **k):
        asked.append(model)
        if model == "a/dead":
            time.sleep(5)
        d = types.SimpleNamespace(content='{"action":"done"}', tool_calls=None, reasoning_content=None)
        return iter([types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)])])
    monkeypatch.setitem(llm._CLIENT, "c", types.SimpleNamespace(chat=types.SimpleNamespace(
        completions=types.SimpleNamespace(create=create))))
    monkeypatch.setattr(config, "MODEL_FIRST_TOKEN_SECONDS", 0.3)
    monkeypatch.setattr(llm, "_resting", {})
    monkeypatch.setattr(llm, "_slow", {})
    b, t = brain.ModelBrain(fast_ref="a/dead", strong_ref="a/alive"), time.monotonic()
    assert b.text("p", "fast") == b.text("p", "fast") == '{"action":"done"}'
    assert asked == ["a/dead", "a/alive", "a/alive"] and time.monotonic() - t < 2


def test_a_search_page_that_wants_a_human_is_said_so_or_asked_elsewhere(monkeypatch):
    import requests
    from core import registry, web_reach
    monkeypatch.setattr(requests, "get", raising=False, value=lambda *a, **k: types.SimpleNamespace(
        text='<form id="challenge-form" action="//duckduckgo.com/anomaly.js">', raise_for_status=lambda: None))
    monkeypatch.setattr(registry, "get", lambda n: None)
    assert not web_reach.web_search("weather")["ok"]
    monkeypatch.setattr(registry, "get", lambda n: types.SimpleNamespace(fn=lambda query: {"ok": True, "text": "24 C"}))
    assert web_reach.web_search("weather") == {"ok": True, "text": "24 C", "query": "weather", "via": "Exa"}


def test_stop_reaches_a_screen_step_that_is_waiting_for_the_model():
    """2026-12-22 14:22: "Stop" was pressed and the step went on waiting for a silent model."""
    import inspect
    from core.agent import Agent
    src = inspect.getsource(Agent.operate)
    assert src.index("llm.set_abort(lambda") < src.index("o.run(goal)") < src.index("llm.set_abort(None)")


def test_eyes_that_are_down_are_not_asked_again_at_once(monkeypatch):
    """2026-12-22 14:29: 503 from every vision model, a 25 s silence asked twice, and all of it again a moment later."""
    import types as t
    import vision
    asked = []

    def create(model=None, **k):
        asked.append(model)
        raise RuntimeError("Request timed out." if "silent" in model else "503 Service Unavailable")
    monkeypatch.setattr(vision, "_client", t.SimpleNamespace(chat=t.SimpleNamespace(completions=t.SimpleNamespace(create=create))))
    monkeypatch.setattr(vision, "_resting", {})
    monkeypatch.setattr(vision, "_rests", {})
    monkeypatch.setattr(vision.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "VISION_MODEL_ID", "nvidia/busy")
    monkeypatch.setattr(config, "VISION_FALLBACK_MODELS", ("nvidia/silent",))
    for _ in range(3):
        with pytest.raises(Exception) as e:
            vision._ask("q", "b64")
        assert vision._busy_error(e.value)
    assert asked == ["nvidia/busy", "nvidia/busy", "nvidia/silent"] or asked == ["busy", "busy", "silent"], asked
