"""2026-12-22 15:42-15:44: "She's not listening to me anymore." Every phrase was understood word for word; two were put
aside because of a sound without words, one waited 7 s, and "stop" waited for a busy server."""
import time

import pytest

import command_policy
import deadline
from core import hearing_turns as ht
from core import registry


class Ear(ht.Ear):
    """who() decided by the test: the pcm is the speaker's name."""
    def who(self, ph, s):
        return ph.pcm, "test"


@pytest.fixture
def ear(monkeypatch):
    monkeypatch.setattr(ht, "listen", lambda pcm, rate=16000, **k: ht.Sound(level=500, voiced_seconds=0.5))
    e = Ear()
    e.at = 100.0

    def say(who, text, later=5.0):
        e.at += later
        ph = ht.Phrase(e.at, e.at + 2, who, 16000, text, e.at + 2.3)
        e.at += 2
        return [t for t in e.hear(ph) + e.flush() if t.speaker == "owner"]
    e.say = say
    return e


def test_a_sound_without_words_is_nobody(ear):
    assert ear.say("owner", "Eva, minimize the profiler, then check my Wi-Fi name.")[0].addressed
    ear.say("other", "")
    ear.say("other", "Um")
    t = ear.say("owner", "Minimize the command prompt window that is open, then check my Wi-Fi name.", 20)[0]
    assert t.addressed, t.why


def test_what_the_owner_says_while_she_works_is_about_the_work(ear):
    ear.say("owner", "Eva, minimize the profiler.")
    ear.busy = lambda: True
    assert ear.say("owner", "I meant the command prompt window.", 50)[0].addressed
    ear.busy = lambda: False
    assert not ear.say("owner", "I meant the command prompt window.", 100)[0].addressed, "to nobody, long after"


def test_with_real_company_a_request_counts_only_in_the_middle_of_talking_with_her(ear):
    ear.say("owner", "Eva, what time is it?")
    ear.say("other", "and that is how you cook rice")
    assert ear.say("owner", "Open the report from yesterday.")[0].addressed
    ear.say("other", "did you call your mother today", 80)
    t = ear.say("owner", "Can you bring me some water?")[0]
    assert not t.addressed and "not named" in t.why


@pytest.mark.parametrize("text,held", [("Then check my Wi-Fi name which I'm connected to.", False),
                                       ("and check my Wi-Fi name which I'm connected to", True), ("Can you open", True)])
def test_a_sentence_that_has_ended_is_not_waited_for(ear, monkeypatch, text, held):
    ear.unfinished = lambda t: t.rstrip(".").endswith("to")
    ear.owner.known
    got = ear.hear(ht.Phrase(10, 12, "owner", 16000, "Eva, " + text, 12.3))
    assert (ear.held is not None) is held and bool(got) is not held


def test_stop_does_not_wait_for_a_slow_tool():
    said = {"stop": False}
    import threading
    threading.Timer(0.3, lambda: said.update(stop=True)).start()
    t = time.monotonic()
    r = deadline.run_with_deadline("look", lambda: time.sleep(5), 10, stopped=lambda: said["stop"])
    assert r["stopped"] and time.monotonic() - t < 1.5
    assert deadline.run_with_deadline("quick", lambda: 7, 10, stopped=lambda: False) == 7


def test_numbers_given_as_text_are_numbers():
    class T:
        params = {"window_handle": {"type": "integer"}, "w": {"type": "number"}, "on": {"type": "boolean"}, "s": {"type": "string"}}
    assert registry.as_declared(T, {"window_handle": "1509316", "w": "1.5", "on": "true", "s": "12"}) == \
        {"window_handle": 1509316, "w": 1.5, "on": True, "s": "12"}
    assert registry.as_declared(T, {"window_handle": "the first"}) == {"window_handle": "the first"}


@pytest.mark.parametrize("cmd,free", [("netsh wlan show interfaces", True), ("netsh wlan delete profile x", False),
                                      ("netsh wlan show profile x key=clear", False), ("netsh interface set interface x", False)])
def test_reports_about_the_network_need_no_approval(cmd, free):
    assert command_policy.is_read_only(command_policy.parse(cmd)[0]) is free
