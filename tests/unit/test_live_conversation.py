"""A conversation as it happens: she gives way at once, picks up again, and starts talking before she has
finished thinking (core/floor.py, core/live_reply.py, core/speaker.py, core/runtime.py, voice._MomentWatch)."""
import os
import tempfile
import threading
import time
import types
import wave

import numpy as np
import pytest

import config
from core import floor, llm
from core.hearing_turns import EvaOutput
from core.live_reply import LiveReply
from core.runtime import Runtime
from core.speaker import Speaker


class FakeVoice:
    """Synthesis takes `synth` s; a line lasts len/`cps` s and is 'played' by waiting, until stopped."""

    def __init__(self, synth=0.02, cps=100.0):
        self.synth, self.cps = synth, cps
        self.played, self.starts, self.made = [], [], []
        self._cut, self.playing = threading.Event(), False

    def synthesize(self, text):
        time.sleep(self.synth)
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x01\x00" * int(8000 * len(text) / self.cps))
        self.made.append((path, text))
        return path

    def play_file(self, path):
        with wave.open(path, "rb") as w:
            seconds = w.getnframes() / w.getframerate()
        self._cut.clear()
        self.playing = True
        self.starts.append(time.monotonic())
        cut = self._cut.wait(seconds)
        self.playing = False
        self.played.append((dict(self.made)[path], round(seconds, 2), cut))
        return cut

    def stop_speaking(self):
        was = self.playing
        self._cut.set()
        return was

    def discard(self, path):
        os.path.exists(path) and os.remove(path)


def until(what, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def speaker():
    v = FakeVoice()
    s = Speaker(v, show_bubble=lambda t, ms: None, set_status=lambda t: None)
    yield s, v
    s.shutdown()


LINE = "The train leaves at nine and it takes about four hours to reach the coast from here tonight."


# ---- giving way ------------------------------------------------------------------------------------------------
def test_she_stops_at_once_and_picks_the_line_up_where_it_was(speaker):
    s, v = speaker
    v.cps = 40.0
    s.say(LINE)                                     # about 2.3 s
    assert until(lambda: v.playing)
    time.sleep(1.2)
    t = time.monotonic()
    assert s.yield_floor() and s.holding()
    assert until(lambda: not v.playing) and time.monotonic() - t < 0.1
    heard = s.heard_so_far()
    assert LINE.startswith(heard) and 10 < len(heard) < len(LINE) - 20
    s.resume_floor()
    assert s.wait_idle(5)
    full, rest = v.played[0][1], v.played[1][1]
    assert len(v.played) == 2 and rest < full - 0.2, "the line was picked up in the middle, not said again"
    assert not [p for p, _ in v.made if os.path.exists(p)], "every sound file is thrown away"


def test_words_for_her_drop_the_rest_of_the_line_and_what_was_queued(speaker):
    s, v = speaker
    s.say(LINE)
    s.say("And one more thing about the coast.")
    assert until(lambda: v.playing)
    s.yield_floor()
    assert s.stop() is True and s.wait_idle(2)
    assert len(v.played) == 1 and not s.holding()
    time.sleep(0.1)
    assert not [p for p, _ in v.made if os.path.exists(p)]


def test_giving_way_between_two_lines_holds_the_next_one(speaker):
    s, v = speaker
    v.synth = 0.2
    s.say(LINE)
    assert s.yield_floor()                          # still being synthesised: nothing plays yet
    time.sleep(0.4)
    assert not v.played and not v.playing
    s.resume_floor()
    assert s.wait_idle(3) and v.played[0][2] is False


def test_a_silence_that_never_resolves_does_not_leave_her_mute(speaker, monkeypatch):
    s, v = speaker
    monkeypatch.setattr("core.speaker.HOLD_QUIET_SECONDS", 0.3)
    talking = {"on": True}
    s.person_speaking = lambda: talking["on"]
    s.say(LINE)
    assert until(lambda: v.playing)
    s.yield_floor()
    time.sleep(0.6)
    assert s.holding(), "she waits as long as somebody is still talking"
    talking["on"] = False
    assert s.wait_idle(3) and v.played[-1][2] is False


# ---- whose sound is it? ------------------------------------------------------------------------------------------
def _speech(seconds, loud, seed=0, rate=16000):
    rng = np.random.default_rng(seed)
    n = int(seconds * rate)
    syllables = 0.15 + 0.85 * np.abs(np.sin(2 * np.pi * 2.1 * np.arange(n) / rate + seed))
    return rng.normal(0, loud, n).astype(np.float32) * syllables


def _watch(echo, person=None, person_at=None, voice_level=None, gate=12, seconds=8.0, volume_up_at=None):
    """Seconds after which she would give way; None if she never does."""
    rate, chunk = 16000, 1024
    her = _speech(seconds, 3000, seed=1)
    out = EvaOutput()
    out.played(0.0, her.astype(np.int16).tobytes(), rate, "x")
    mic = np.random.default_rng(5).normal(0, 4, len(her)).astype(np.float32)
    lag = int(0.18 * rate)
    share = np.full(len(her), echo, np.float32)
    if volume_up_at:
        share[int(volume_up_at * rate):] *= 6
    mic[lag:] += her[:-lag] * share[lag:]
    if person is not None:
        a = int(person_at * rate)
        mic[a:a + len(person)] += person[: len(mic) - a]
    w = floor.FloorWatch(chunk / rate)
    for i in range(0, len(mic) - chunk, chunk):
        t1 = (i + chunk) / rate
        level = float(np.sqrt((mic[i:i + chunk] ** 2).mean()))
        if w.feed(level, out.loudest(t1 - 0.5 - chunk / rate, t1), gate, voice_level):
            return t1, w
    return None, w


@pytest.mark.parametrize("echo", [0.0, 0.02, 0.15, 0.4])
def test_her_own_voice_never_stops_her(echo):
    assert _watch(echo)[0] is None


@pytest.mark.parametrize("echo,loud", [(0.0, 700), (0.02, 700), (0.15, 3000)])
def test_the_person_is_noticed_within_half_a_second(echo, loud):
    at, _ = _watch(echo, _speech(2.0, loud, seed=9), 3.0, voice_level=loud * 0.8)
    assert at is not None and 3.0 < at < 3.6


def test_a_knock_is_not_somebody_talking():
    assert _watch(0.02, _speech(0.12, 6000, seed=3), 3.0, voice_level=700)[0] is None


def _go_on(w, ratio, seconds=3.0):
    """She talks on, her echo at `ratio`: does she stop again?"""
    return any(w.feed(3000 * ratio, 3000, 12) for _ in range(int(seconds / w.sec)))


def test_volume_turned_up_stops_her_once_not_for_ever():
    at, w = _watch(0.1, volume_up_at=3.0)
    assert at is not None and _go_on(w, 0.6)
    w.false_alarm()
    assert not _go_on(w, 0.6)


def test_a_cough_does_not_make_her_deaf_to_the_next_interruption():
    _, w = _watch(0.0, _speech(0.6, 5000, seed=3), 3.0)
    w.false_alarm()
    assert not _go_on(w, 0.001) and _go_on(w, 0.8, 0.4)


@pytest.mark.parametrize("text,yes", [("mm-hm", True), ("yeah", True), ("okay, right", True), ("go on", True),
                                      ("yeah but why", False), ("okay stop", False), ("really?", False),
                                      ("open it", False), ("", False)])
def test_listening_is_not_interrupting(text, yes):
    assert floor.only_listening(text) is yes


# ---- talking while thinking ----------------------------------------------------------------------------------------
def _live(text, size=3, reasoning="", **kw):
    said, felt = [], []
    lr = LiveReply(said.append, felt.append, **kw).begin()
    if reasoning:
        lr.reasoning(reasoning)
    for i in range(0, len(text), size):
        lr.feed(text[i:i + size])
    return lr, said, felt


def test_the_opening_is_said_before_the_reply_is_complete():
    lr, said, felt = _live("[curious] It rains because warm air rises and cools. The water in it turns to dr")
    assert said == ["It rains because warm air rises and cools."] and felt == ["curious"]


@pytest.mark.parametrize("reply", [
    "I've opened Notepad for you. Anything else you want in it?",
    "Done. The file is saved in Documents.",
    "We need to resize the window first. Let me call it.",
    "Use move_window for that. Then it fits.",
    '{"x": 1} is what I sent. Then it worked.',
    "(No response needed.) The person is away.",
    "[voice] Hello there. How are you today?",
    "<think>Well. This is private. </think>Hello.",
    "Here are three options:\n1. The first one. It is good.\n2. The second.",
    "Let me know if you need anything else. Bye now.",
])
def test_nothing_is_said_early_that_a_check_could_take_back(reply):
    assert _live(reply)[1] == []


def test_leaked_private_thinking_is_not_said():
    t = "The capital of France is a simple question. Answer in one line. Paris."
    assert _live(t, reasoning=t)[1] == []


def test_a_claim_after_an_honest_opening_waits_for_its_check():
    lr, said, _ = _live("That folder had two files in it. I've moved both to Archive. It looks tidy now.")
    assert said == ["That folder had two files in it."]


def test_a_long_reply_is_opened_not_recited_unless_she_chose_to():
    text = "Rain begins with heat. " * 12 + "End"
    assert len(_live(text)[1]) == 2
    assert len(_live("[read aloud] " + text)[1]) == 12


@pytest.mark.parametrize("said_first,rest", [("Dr. Sen is in today.", " He leaves"), ("It costs 3.5 lakh.", " That is"),
                                             ("Ask J. Roy first.", " He")])
def test_abbreviations_do_not_end_a_sentence(said_first, rest):
    assert _live(said_first + rest)[1] == [said_first]


def test_a_retried_call_does_not_say_its_opening_twice():
    lr, said, _ = _live("It is nine o'clock now. And ")
    lr.restart()
    lr.feed("The time is nine o'clock. And more is coming here.")
    assert said == ["It is nine o'clock now."]


# ---- the whole turn, through the real runtime, speaker and model client ----------------------------------------------
class Streaming:
    """The model client: writes `text` at `cps` characters a second, as the provider does."""

    def __init__(self, text, cps):
        self.text, self.cps = text, cps
        self.chat = types.SimpleNamespace(completions=self)
        self.finished = None

    def create(self, **kw):
        def go():
            for i in range(0, len(self.text), 8):
                time.sleep(8 / self.cps)
                d = types.SimpleNamespace(content=self.text[i:i + 8], tool_calls=None, reasoning_content=None)
                yield types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)])
            self.finished = time.monotonic()
        return go()


class PlainAgent:
    """Agent.handle without the desktop: the same calls into core.llm around the same live reader."""

    def __init__(self):
        self.busy, self.activity, self.live, self.heard_only, self.on_feeling = False, "", None, None, None
        self.seen = []

    def handle(self, text, mode="voice", should_abort=None):
        self.seen.append((text, self.heard_only))
        self.heard_only = None
        llm.set_live(self.live.begin() if self.live is not None else None)
        try:
            return llm.call([{"role": "user", "content": text}], "s", [])["content"]
        finally:
            llm.set_live(None)


ANSWER = ("Rain starts when warm air carries water up from the sea. High up the air is cold, so the water gathers "
          "into drops. When the drops are heavy enough they fall. That is why hills by the coast are so wet.")


def _turn(monkeypatch, early, text=ANSWER, cps=100.0):
    monkeypatch.setattr(config, "SPEAK_WHILE_THINKING", early, raising=False)
    client = Streaming(text, cps)
    monkeypatch.setitem(llm._CLIENT, "c", client)
    monkeypatch.setattr(config, "MODEL_FALLBACKS", (), raising=False)
    v, shown, notes = FakeVoice(cps=400.0), [], []
    s = Speaker(v, show_bubble=lambda t, ms: shown.append(t), set_status=lambda t: None)
    rt = Runtime(PlainAgent(), s, show_text=lambda t, ms: shown.append(t), on_message=lambda r, t: notes.append((r, t)))
    rt.start()
    t0 = time.monotonic()
    rt.submit("why does it rain", "voice")
    assert until(lambda: any(r == "eva" for r, _ in notes), 8) and s.wait_idle(5)
    s.shutdown()
    return v.starts[0] - t0, [p[0] for p in v.played], shown, notes, client


def test_she_starts_long_before_the_reply_is_written_and_says_it_once(monkeypatch):
    before, said_before, _, _, _ = _turn(monkeypatch, False)
    after, said_after, shown, notes, _ = _turn(monkeypatch, True)
    print(f"first sound: {before:.2f} s -> {after:.2f} s")
    assert before > 1.8 and after < 0.9
    assert " ".join(said_after) == " ".join(said_before), "the same words, none lost and none repeated"
    assert shown[-1] == ANSWER and [t for r, t in notes if r == "eva"] == [ANSWER]


def test_talking_over_her_is_answered_knowing_what_was_heard(monkeypatch):
    monkeypatch.setattr(config, "SPEAK_WHILE_THINKING", True, raising=False)
    monkeypatch.setitem(llm._CLIENT, "c", Streaming("Sure, here it is then.", 2000))
    v = FakeVoice(cps=30.0)
    s = Speaker(v, show_bubble=lambda t, ms: None, set_status=lambda t: None)
    a = PlainAgent()
    rt = Runtime(a, s, show_text=lambda t, ms: None)
    rt.start()
    s.say(LINE)
    assert until(lambda: v.playing)
    time.sleep(1.0)
    s.yield_floor()
    rt.heard("mm-hm", {"ready": True})
    assert until(lambda: v.playing) and not a.seen, "a nod in words: she goes on"
    s.yield_floor()
    assert until(lambda: not v.playing)
    time.sleep(0.05)
    rt.heard("what about the bus instead", {"ready": True})
    assert until(lambda: a.seen, 2)
    text, cut = a.seen[0]
    assert text.startswith("what about the bus") and LINE.startswith(cut["heard"]) and 5 < len(cut["heard"]) < len(LINE)
    s.shutdown()


# ---- the moments, from sound ------------------------------------------------------------------------------------------
def test_moments_come_as_they_happen_not_after_the_phrase(monkeypatch):
    import voice
    monkeypatch.setitem(voice._moments, "hooks", [])
    got, clock = [], {"t": 0.0}
    voice.on_person(lambda k: got.append((k, round(clock["t"], 2))))
    rate, chunk = 16000, 1024
    x = np.concatenate([np.random.default_rng(1).normal(0, 3, rate * 1), _speech(2.2, 900, 2),
                        np.random.default_rng(2).normal(0, 3, int(rate * 0.6)), _speech(1.0, 900, 4),
                        np.random.default_rng(3).normal(0, 3, rate * 2)]).astype(np.int16)
    ep = voice.Endpointer(rate, 2, chunk, 12)
    w = voice._MomentWatch(chunk / rate)
    w.nodded = -99
    ended = None
    for i in range(0, len(x) - chunk, chunk):
        clock["t"] = (i + chunk) / rate
        b = x[i:i + chunk].tobytes()
        if ep.feed(b):
            ended = clock["t"]
        w.step(ep, voice._rms(b), clock["t"] + 100, False, 0.0)
    kinds = [k for k, _ in got]
    assert kinds == ["start", "pause"] and 1.2 < got[0][1] < 1.7, got
    assert got[1][1] < ended - 0.7, "a nod as they stop, well before the phrase is judged over"
    # a breath later in a longer request earns a nod
    ep, w = voice.Endpointer(rate, 2, chunk, 12), voice._MomentWatch(chunk / rate)
    got.clear()
    long = np.concatenate([x[:rate], _speech(4.6, 900, 2), x[:rate // 2 + 4000], _speech(1.0, 900, 4)]).astype(np.int16)
    for i in range(0, len(long) - chunk, chunk):
        clock["t"] = (i + chunk) / rate
        b = long[i:i + chunk].tobytes()
        ep.feed(b)
        w.step(ep, voice._rms(b), clock["t"] + 100, False, 0.0)
    assert [k for k, _ in got] == ["start", "pause"]


def test_what_she_was_cut_off_from_saying_is_not_counted_as_heard():
    out = EvaOutput()
    out.played(10.0, _speech(5, 2000).astype(np.int16).tobytes(), 16000, "a line")
    out.stopped(11.0)
    assert out.speaking(10.5, 10.6) and not out.speaking(11.2, 14.0) and abs(out.last_end(20) - 11.0) < 0.01


# ---- everything together, in real time: capture -> her ear -> runtime -> voice, with her echo in the microphone -------
class Room:
    """A microphone stream: room noise, her voice coming back, and what the person says, in real time."""

    def __init__(self, echo):
        self.rate, self.chunk, self.echo = 16000, 1024, echo
        self.t0, self.n, self.tracks = time.monotonic(), 0, []
        self.rng = np.random.default_rng(0)

    def add(self, at, x, gain=1.0):
        self.tracks.append([at, x * gain])

    def cut(self, at):
        for t in self.tracks:
            if t[1] is getattr(self, "hers", None) and t[0] < at:
                t[1] = t[1][: max(0, int((at - t[0]) * self.rate))]

    def read(self, chunk):
        self.n += 1
        end = self.t0 + self.n * chunk / self.rate
        time.sleep(max(0.0, end - time.monotonic()))
        out = self.rng.normal(0, 4, chunk)
        for at, x in list(self.tracks):
            s = int((end - chunk / self.rate - at) * self.rate)
            lo, hi = max(0, s), min(len(x), s + chunk)
            if hi > lo:
                out[lo - s:hi - s] += x[lo:hi]
        return np.clip(out, -32000, 32000).astype(np.int16).tobytes()


class RoomVoice(FakeVoice):
    """Plays into the room, and tells her ear what she plays, as voice.play_file does."""

    def __init__(self, room, ear):
        super().__init__()
        self.room, self.ear = room, ear

    def synthesize(self, text):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        x = _speech(len(text) / 15.0, 3000, seed=len(text))
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(x.astype(np.int16).tobytes())
        self.made.append((path, text))
        return path

    def play_file(self, path):
        with wave.open(path, "rb") as w:
            pcm = w.readframes(w.getnframes())
        now = time.monotonic()
        self.ear.played(now, pcm, 16000, dict(self.made)[path])
        self.room.hers = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) * self.room.echo
        self.room.tracks.append([now + 0.15, self.room.hers])
        return super().play_file(path)

    def stop_speaking(self):
        was = super().stop_speaking()
        self.ear.eva.stopped(time.monotonic())
        self.room.cut(time.monotonic() + 0.15)
        return was


@pytest.mark.parametrize("echo", [0.0, 0.1])
def test_live_somebody_talks_over_her(monkeypatch, echo):
    import speech_recognition as sr
    import voice
    from core import hearing_turns
    from eva_app import conversation

    class AudioData:
        def __init__(self, data, rate, width):
            self.frame_data, self.sample_rate, self.sample_width = data, rate, width

    monkeypatch.setattr(sr, "AudioData", AudioData, raising=False)
    monkeypatch.setattr(config, "STT_SPLIT_SPEAKERS", False, raising=False)
    monkeypatch.setattr(hearing_turns.SPEAKER, "failed", True)
    monkeypatch.setitem(voice._moments, "hooks", [])
    ear = hearing_turns.Ear()
    monkeypatch.setitem(voice._ear, "ear", ear)
    room = Room(echo)
    v = RoomVoice(room, ear)
    monkeypatch.setattr(voice, "is_speaking", lambda: v.playing)
    s = Speaker(v, show_bubble=lambda t, ms: None, set_status=lambda t: None)
    agent, body = PlainAgent(), []
    monkeypatch.setitem(llm._CLIENT, "c", Streaming("Yes, of course I can.", 2000))
    rt = Runtime(agent, s, show_text=lambda t, ms: None)
    rt.start()
    avatar = types.SimpleNamespace(set_avatar_state=lambda x: body.append(x), set_activity=lambda x: body.append(x),
                                   acknowledge=lambda: body.append("nod"))
    conversation.install(types.SimpleNamespace(avatar=avatar, bridge=types.SimpleNamespace(fire=lambda f: f()),
                                               speaker=s, agent=agent))
    words = {"next": ""}
    source = type("Src", (), {"SAMPLE_RATE": 16000, "SAMPLE_WIDTH": 2, "CHUNK": 1024, "stream": room,
                              "__enter__": lambda self: self, "__exit__": lambda self, *a: False})()
    heard = lambda text, info=None: rt.heard(text, info)          # noqa: E731
    listener = voice._ContinuousListener(types.SimpleNamespace(energy_threshold=12), source,
                                         lambda r, audio: voice._ear_hear(ear, audio, words["next"], heard), 20)
    stop = listener.start()
    try:
        time.sleep(0.8)
        s.say("The train leaves at nine in the morning and it takes about four hours to get from here to the coast, "
              "and then there is a small bus that goes along the sea to the village.")
        assert until(lambda: v.playing)
        time.sleep(2.5)
        assert v.playing and not s.holding(), "her own voice coming back does not stop her"

        # a cough: she pauses, nothing was said, she carries on
        words["next"] = ""
        room.add(time.monotonic(), _speech(0.45, 5000, seed=11))
        assert until(s.holding, 1.0), "she gave way"
        assert until(lambda: v.playing and not s.holding(), 5.0), "and carried on"
        assert not agent.seen

        # words for her: she stops for good, within half a second, and answers them
        time.sleep(1.5)
        assert v.playing
        words["next"] = "can you check the bus times as well"
        t = time.monotonic()
        room.add(t, _speech(2.0, 5000, seed=12))
        assert until(lambda: not v.playing, 1.0)
        print(f"echo {echo}: silent {time.monotonic() - t:.2f} s after the person began")
        assert until(lambda: agent.seen, 5.0)
        text, cut = agent.seen[0]
        assert "bus times" in text and cut["heard"].startswith("The train leaves")
        assert until(lambda: any(t == "Yes, of course I can." for t, _, _ in v.played), 4.0)
        assert "listening" in body
    finally:
        stop()
        s.shutdown()
