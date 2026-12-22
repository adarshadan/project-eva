"""Her own voice on this PC: the same whether or not a server is up, and never a reason for silence."""
import os
import time
import types
import wave

import numpy as np
import pytest

import config
import tts_local as tl


class Engine:
    sample_rate = 44100

    def __init__(self):
        self.said = []

    def get_voice_style(self, name):
        return "style " + name

    def synthesize(self, text, style, **k):
        self.said.append((text, style))
        return np.full((1, 4410), 0.5, np.float32), [0.1]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(config, "TTS_BACKEND", "local")
    monkeypatch.setattr(config, "TTS_LOCAL_STYLE", "F4", raising=False)
    monkeypatch.setattr(tl, "_state", {"engine": None, "styles": {}, "thread": None, "again_at": 0.0, "downloading": False})
    monkeypatch.setattr(tl, "LOAD_WAIT_SECONDS", 0.5)
    tl._loaded.clear()


def test_a_line_becomes_a_sound_file_in_the_chosen_voice():
    e = Engine()
    tl.warm(lambda: e)
    assert tl._loaded.wait(2)
    p = tl.synthesize("Yes, I can hear you.")
    with wave.open(p) as w:
        assert w.getframerate() == 44100 and w.getnframes() == 4410
    os.remove(p)
    assert e.said[-1] == ("Yes, I can hear you.", "style F4")


def test_while_it_downloads_nobody_waits_for_it():
    def slow():
        tl._state["downloading"] = True
        time.sleep(1.5)
        return Engine()
    tl.warm(slow)
    time.sleep(0.05)
    t = time.monotonic()
    with pytest.raises(RuntimeError):
        tl.synthesize("Hello")
    assert time.monotonic() - t < 0.3


def test_a_failed_load_is_not_repeated_on_every_line(monkeypatch):
    tries = []
    monkeypatch.setattr(tl, "_open", lambda: tries.append(1) or 1 / 0)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            tl.synthesize("Hello")
    assert len(tries) == 1


def test_the_online_voice_answers_until_hers_is_there(monkeypatch):
    import voice
    monkeypatch.setattr(voice, "prime_audio", lambda: None)
    monkeypatch.setattr(voice, "_online_attempt", lambda text: "/tmp/edge.mp3")
    monkeypatch.setitem(voice._online, "down_until", 0)
    monkeypatch.setattr(tl, "synthesize", lambda text: (_ for _ in ()).throw(RuntimeError("not ready")))
    assert voice.synthesize("Hi") == "/tmp/edge.mp3"
    monkeypatch.setattr(tl, "synthesize", lambda text: "/tmp/own.wav")
    assert voice.synthesize("Hi") == "/tmp/own.wav" and voice.voice_source() == "own"
