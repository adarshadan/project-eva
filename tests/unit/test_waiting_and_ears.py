"""2026-12-22, eva.log 12:08-12:10: she ignored the person twice ("far fainter than the owner"), then heard them and
never answered. A service that hangs must cost seconds, and a new microphone must not make the owner a stranger."""
import time
import types

import numpy as np
import pytest

import config
from core import hearing_turns as ht
from core import llm


class Stream(list):
    closed = False

    def close(self):
        self.closed = True


def chunk(text):
    d = types.SimpleNamespace(content=text, tool_calls=None, reasoning_content=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)])


def client(answers, asked):
    def create(model=None, **k):
        asked.append(model)
        return answers[model]()
    return types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))


@pytest.fixture
def two_models(monkeypatch):
    monkeypatch.setattr(config, "MODEL_ID", "a/slow")
    monkeypatch.setattr(config, "MODEL_FALLBACKS", ("a/quick",))
    monkeypatch.setattr(config, "MODEL_FIRST_TOKEN_SECONDS", 0.4, raising=False)
    monkeypatch.setattr(llm, "_resting", {})
    llm.set_abort(None)
    asked = []

    def use(slow):
        monkeypatch.setitem(llm._CLIENT, "c", client({"a/slow": slow, "a/quick": lambda: Stream([chunk("Yes, I hear you.")])},
                                                      asked))
        return asked
    return use


def test_a_model_that_never_begins_is_left_for_the_next(two_models):
    asked = two_models(lambda: time.sleep(5) or Stream([chunk("late")]))
    t = time.monotonic()
    out = llm._REAL_CALL([{"role": "user", "content": "can you hear me"}], "s", None)
    assert out["content"] == "Yes, I hear you." and asked == ["a/slow", "a/quick"]
    assert time.monotonic() - t < 2 and "a/slow" in llm._resting


def test_a_model_that_has_begun_may_take_its_time(two_models):
    def slow():
        def g():
            yield chunk("One")
            time.sleep(0.8)
            yield chunk(" two.")
        return g()
    asked = two_models(slow)
    assert llm._REAL_CALL([{"role": "user", "content": "x"}], "s", None)["content"] == "One two."
    assert asked == ["a/slow"]


def test_stop_does_not_wait_for_a_server_that_says_nothing(two_models, monkeypatch):
    monkeypatch.setattr(config, "MODEL_FIRST_TOKEN_SECONDS", 0, raising=False)
    two_models(lambda: time.sleep(5) or Stream([]))
    t0 = time.monotonic()
    llm.set_abort(lambda: "stop" if time.monotonic() - t0 > 0.2 else None)
    try:
        out = llm._REAL_CALL([{"role": "user", "content": "x"}], "s", None)
    finally:
        llm.set_abort(None)
    assert out.get("aborted") and time.monotonic() - t0 < 1.5


def test_an_error_from_the_server_still_arrives_as_that_error():
    p = llm._Pump(lambda: (_ for _ in ()).throw(ValueError("bad schema")))
    with pytest.raises(ValueError):
        list(p.chunks())


def sound(level, e):
    return types.SimpleNamespace(level=level, embedding=e, voiced_seconds=1.5, print_=None, high=0)


def phrase():
    return ht.Phrase(0.0, 2.0, b"\0\0" * 32000, 16000, "can you hear me", 2.0)


E1 = np.eye(1, 256, 0).ravel()
E2 = np.eye(1, 256, 1).ravel()


def test_a_quiet_microphone_does_not_make_the_owner_a_stranger():
    ear = ht.Ear()
    ear.owner.on_device("Earbuds")
    ear.owner.levels, ear.owner.embeds = [6663.0] * 5, [E1]
    ear.owner.on_device("Laptop microphone")
    assert ear.owner.level() is None
    assert ear.who(phrase(), sound(535, E1))[0] == "owner"
    assert ear.who(phrase(), sound(535, E2))[0] == "other", "another voice is still another voice"
    ear.owner.on_device("Earbuds")
    assert ear.owner.level() == 6663.0
    assert ear.who(phrase(), sound(535, E1))[0] == "owner", "clearly their voice, only quieter"
    assert ear.who(phrase(), sound(535, None))[0] == "other"


def test_levels_are_kept_for_each_microphone(tmp_path):
    p = str(tmp_path / "v.npz")
    a = ht.OwnerVoice()
    a.on_device("Earbuds"); a.levels = [6000.0]; a.on_device("Laptop"); a.levels = [500.0]; a.embeds = [E1]
    a.save(p)
    b = ht.OwnerVoice(); b.load(p)
    assert b.level() is None
    b.on_device("Laptop"); assert b.level() == 500.0
    b.on_device("Earbuds"); assert b.level() == 6000.0
    np.savez(p, embeds=np.array([E1]), prints=np.zeros((0, 64)), levels=np.array([6663.0]), highs=np.zeros(0))
    c = ht.OwnerVoice(); c.load(p); c.on_device("Laptop")
    assert c.known and c.level() is None, "an old file: the voice is kept, a level from an unknown microphone is not"


def test_her_younger_voice_is_higher_and_the_same_words():
    import tts_nvidia
    x = (8000 * np.sin(2 * np.pi * 240 * np.arange(44100) / 44100)).astype(np.int16)
    y = np.frombuffer(tts_nvidia.younger(x.tobytes(), 1.08), np.int16)
    hz = np.abs(np.fft.rfft(y)).argmax() * 44100 / len(y)
    assert abs(hz - 240 * 1.08) < 2 and len(y) == int(44100 / 1.08)
    assert tts_nvidia.younger(x.tobytes(), 1.0) == x.tobytes()


def test_her_voice_service_may_not_keep_her_silent(monkeypatch):
    import tts_nvidia
    t = time.monotonic()
    with pytest.raises(TimeoutError):
        tts_nvidia._in_time(lambda: time.sleep(3), 0.2)
    assert time.monotonic() - t < 1


def test_a_busy_server_is_one_plain_line_in_the_console():
    from logger import plain_error

    class Rpc(Exception):
        def code(self):
            return types.SimpleNamespace(name="DEADLINE_EXCEEDED")
    assert "busy" in plain_error(Rpc("a\nb")) and "\n" not in plain_error(Rpc("a\nb"))
    assert plain_error(ValueError("x\ny")) == "ValueError: x y"


def asked(ear, text, t, e, level):
    import unittest.mock as um
    ph = ht.Phrase(t, t + 2.0, b"\0\0" * 32000, 16000, text, t + 2.0)
    with um.patch.object(ht, "listen", lambda pcm, rate, **k: sound(level, e)):
        return [x for x in ear.hear(ph) + ear.tick(t + 60) if x.addressed]


def test_the_morning_of_22_december_word_for_word():
    """Learnt on the earbuds at 6663; the laptop's microphone hears the same person at about 300, and differently."""
    rng = np.random.default_rng(1)
    other_mic = 0.33 * E1 + np.sqrt(1 - 0.33 ** 2) * E2                 # the same voice, changed by the microphone
    ear = ht.Ear()
    ear.owner.on_device("Headset (OPPO Enco Buds3 Pro+)")
    ear.owner.levels, ear.owner.embeds = [6663.0] * 9, [E1] * 9
    ear.owner.on_device("Microphone Array (Realtek(R) Au)")
    for i, line in enumerate(("are you able to hear me", "are you able to hear me clearly", "you are can you hear me please respond",
                              "open notepad")):
        assert asked(ear, line, 100.0 * (i + 1), other_mic, 253 + 20 * i), line


def test_a_call_to_her_counts_whoever_seems_to_say_it_but_not_in_a_conversation():
    ear = ht.Ear()
    ear.owner.on_device("m")
    ear.owner.levels, ear.owner.embeds = [3000.0], [E1]
    assert asked(ear, "can you hear me", 100.0, E2, 2900)
    assert not asked(ear, "what a lovely day", 200.0, E2, 2900)
    assert not asked(ear, "can you hear me", 205.0, E2, 2900), "somebody on the phone or the television"


def test_a_service_that_stays_down_is_asked_less_and_less_often():
    from logger import Rest
    r = Rest()
    assert [r.failed(60) for _ in range(5)] == [60, 180, 540, 900, 900]
    r.worked()
    assert r.failed(60) == 60
