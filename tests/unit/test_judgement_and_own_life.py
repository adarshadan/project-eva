"""Judgement in the main loop (core/judgement.py) and her own life (core/own_life.py), alone and through the real agent."""
import json
import os
import time
import types

import pytest

import config
import permissions
from core import judgement, llm, own_life, registry
from core.agent import Agent


# ---- judgement on its own ------------------------------------------------------------------------------------------
class World(judgement.Look):
    def __init__(self):
        self.files, self.open = {}, []

    def exists(self, p): return p in self.files or any(f.startswith(p + "/") for f in self.files)
    def text(self, p, limit=0): return self.files[p]
    def names(self, p): return [f.rsplit("/", 1)[1] for f in self.files if f.startswith(p + "/")]
    def windows(self): return self.open


def test_a_plan_is_ticked_by_looking_not_by_her_word():
    w = World()
    j = judgement.Judgement(w)
    assert j.make_plan([{"do": "Write the list", "check": "file_contains", "target": "/d/list.txt", "text": "Green  tea"},
                        {"do": "Close Notepad", "check": "window_closed", "target": "notepad"},
                        {"do": "Colour it", "check": "seen"}])["ok"]
    w.open = ["list.txt - Notepad"]
    assert "[ ] Write the list  (/d/list.txt is not there)" in j.block() and "still open" in j.block()
    w.files["/d/list.txt"], w.open = "milk\ngreen tea\n", []
    j.after("click_coords", {}, True, {"ok": True})
    assert [p["ok"] for p in j.gaps()] == [None], "only the part nobody has looked at is open"
    j.after("look_at_screen", {}, False, {"ok": True})
    assert j.gaps() == [] and j.before_report() is None


def test_she_is_sent_back_twice_and_then_the_report_is_honest():
    j = judgement.Judgement(World())
    j.make_plan([{"do": "Make the folder", "check": "file_exists", "target": "/d/new"}])
    assert "is not there" in j.before_report() and j.before_report() and j.before_report() is None
    assert "make the folder" in j.honest("All done!", False)
    assert "done!" not in j.honest("All done!", False)
    assert j.honest("I couldn't make the folder.", True) == "I couldn't make the folder.", "her own honest words stay"


def test_the_same_failure_is_not_tried_twice_unchanged():
    j, a = judgement.Judgement(World()), {"path": "/x", "content": "1", "reason": "a"}
    bad = {"ok": False, "error": "Permission denied: the file is read-only"}
    assert j.before("write_file", a, True) is None
    j.after("write_file", a, True, bad)
    r = j.before("write_file", {**a, "reason": "another"}, True)
    assert r["repeated"] and "read-only" in r["error"], "she is told why it failed"
    assert j.before("write_file", {**a, "path": "/y"}, True) is None, "something else may be tried"
    j.after("run_command", {"c": "attrib -r"}, True, {"ok": True})
    assert j.before("write_file", a, True) is None, "something changed: now it may work"
    j.after("write_file", a, True, bad)
    j.person_spoke()
    assert j.before("write_file", a, True) is None


def test_something_busy_may_be_tried_once_more_and_no_change_counts_as_failure():
    j = judgement.Judgement(World())
    for n in (1, 2):
        assert j.before("open", {}, True) is None
        j.after("open", {}, True, {"ok": False, "error": "timed out"})
    assert j.before("open", {}, True)["repeated"]
    j.after("click_coords", {"x": 1}, True, {"ok": True, "screen_changed": False})
    assert j.before("click_coords", {"x": 1}, True)["repeated"]


@pytest.mark.parametrize("parts,why", [([], "give parts"), ([{"do": "x", "check": "magic"}], "check must be"),
                                       ([{"do": "x", "check": "file_exists"}], "needs a target"),
                                       ([{"do": "x", "check": "file_contains", "target": "/a"}], "needs text")])
def test_a_plan_that_cannot_be_checked_is_refused(parts, why):
    assert why in judgement.Judgement(World()).make_plan(parts)["error"]


def test_a_check_that_cannot_be_made_is_never_called_a_failure():
    w = World()
    w.windows = lambda: 1 / 0
    j = judgement.Judgement(w)
    j.make_plan([{"do": "Open it", "check": "window_open", "target": "x"}])
    assert "could not be checked" in j.before_report()
    j.before_report()
    assert j.honest("It is open.", False) == "It is open."


# ---- judgement through the real agent ------------------------------------------------------------------------------
class Model:
    """A scripted model: each turn is (text, [(tool, args)]) or fn(messages) -> that."""

    def __init__(self, turns):
        self.turns, self.calls = list(turns), []
        self.chat = types.SimpleNamespace(completions=self)

    def create(self, **kw):
        self.calls.append(kw["messages"])
        t = self.turns.pop(0)
        text, tools = t(kw["messages"]) if callable(t) else t
        N = types.SimpleNamespace
        out = [N(choices=[N(delta=N(content=text, tool_calls=None, reasoning_content=None))])] if text else []
        for i, (n, a) in enumerate(tools):
            out.append(N(choices=[N(delta=N(content=None, reasoning_content=None, tool_calls=[
                N(index=i, id=f"t{i}", function=N(name=n, arguments=json.dumps(a)))]))]))
        return iter(out)


@pytest.fixture
def agent(monkeypatch, tmp_path):
    import core.toolset  # noqa: F401
    monkeypatch.setattr(config, "MODEL_FALLBACKS", (), raising=False)
    monkeypatch.setattr(config, "REPLAY_FAILED_TASKS", False, raising=False)
    monkeypatch.setitem(own_life.LIFE, "it", own_life.OwnLife(str(tmp_path / "life.json")))
    ran = []

    def write(path, content, **kw):
        ran.append(path)
        if "locked" in path:
            return {"ok": False, "error": "Permission denied: the file is locked by another program"}
        with open(path, "w") as f:
            f.write(content)
        return {"ok": True, "path": path}
    tool = registry.get("write_file")
    monkeypatch.setattr(tool, "fn", write)
    monkeypatch.setattr(tool, "checkpoint", False)
    a = Agent(permissions.PermissionGate(lambda r: True))
    a.ran = ran

    def run(request, turns):
        m = Model(turns)
        monkeypatch.setitem(llm._CLIENT, "c", m)
        return a.handle(request, mode="chat"), m
    a.run = run
    return a


def test_done_is_not_accepted_while_a_part_is_missing(agent, tmp_path):
    one, two = str(tmp_path / "one.txt"), str(tmp_path / "two.txt")
    plan = ("make_plan", {"parts": [{"do": "Write one", "check": "file_exists", "target": one},
                                    {"do": "Write two", "check": "file_contains", "target": two, "text": "b"}]})
    reply, m = agent.run("write one.txt and two.txt", [
        ("", [plan, ("write_file", {"path": one, "content": "a"})]),
        ("Both files are written.", []),                                    # not true yet
        ("", [("write_file", {"path": two, "content": "b"})]),
        ("Both files are written.", [])])
    assert reply == "Both files are written." and agent.ran == [one, two]
    sent_back = m.calls[2][-1]["content"]
    assert sent_back.startswith("[system] Not yet") and "two.txt is not there" in sent_back and "one.txt" not in sent_back
    assert "[x] Write one" in m.calls[1][0]["content"], "the plan, as checked, is in front of her"


def test_a_job_that_cannot_be_finished_is_reported_as_unfinished(agent, tmp_path):
    locked = str(tmp_path / "locked.txt")
    w = ("write_file", {"path": locked, "content": "a"})
    reply, m = agent.run("write locked.txt", [
        ("", [("make_plan", {"parts": [{"do": "Write the file", "check": "file_exists", "target": locked}]}), w]),
        ("", [w]), ("All done.", []), ("Everything is ready for you now, all done.", []), ("All done.", []), ("All done.", [])])
    assert agent.ran == [locked], "the identical failed write ran once, not again and again"
    assert "write the file" in reply and "could not finish" in reply


def test_a_simple_request_needs_no_plan_and_costs_no_extra_call(agent, tmp_path):
    f = str(tmp_path / "a.txt")
    reply, m = agent.run("write a.txt", [("", [("write_file", {"path": f, "content": "a"})]), ("It's in a.txt.", [])])
    assert reply == "It's in a.txt." and len(m.calls) == 2


def test_a_long_job_without_a_plan_is_asked_for_one_once(agent, tmp_path):
    fs = [str(tmp_path / f"{i}.txt") for i in range(5)]
    reply, m = agent.run("write five files", [("", [("write_file", {"path": f, "content": "a"})]) for f in fs] + [("Five files are there.", [])])
    asked = [x for x in m.calls[-1] if x["role"] == "user" and "make_plan" in x["content"]]
    assert len(asked) == 1 and reply


# ---- her own life --------------------------------------------------------------------------------------------------
class Clock:
    def __init__(self, text): self.t = time.mktime(time.strptime(text, "%Y-%m-%d %H:%M"))
    def __call__(self): return self.t
    def to(self, text): self.t = Clock(text).t


def card(task, status, why=""):
    return {"task": task, "status": status, "why": why}


@pytest.fixture
def lived(tmp_path):
    c = Clock("2026-12-20 21:00")
    o = own_life.OwnLife(str(tmp_path / "l.json"), clock=c)
    o.woke()
    return o, c


def test_she_wakes_knowing_yesterday_and_offers_what_was_left_once(lived, tmp_path):
    o, c = lived
    for i, t in enumerate(("open the budget sheet", "rename the holiday photos", "tidy downloads")):
        c.t += 60
        o.task(card(t, "done"))
    c.t += 60
    o.task(card("search flights from Kolkata to Hanoi", "failed", "the last step failed"))
    o.slept()
    c.to("2026-12-21 08:30")
    again = own_life.OwnLife(o.path, clock=c)                   # a new start: read from the file
    again.woke()
    said, offer = again.waking()
    assert said == ("Good morning. Yesterday I could not finish this: search flights from Kolkata to Hanoi. "
                    "Shall I try it again?")
    assert offer["text"].startswith("search flights")
    c.t += 600
    again.woke()
    assert again.waking() == (None, None), "a restart is not a new morning"
    c.to("2026-12-22 18:00")
    again.woke()
    said, offer = again.waking()
    assert offer is None and said.startswith("Good evening."), "she does not nag"


def test_finishing_it_later_closes_it_and_a_no_settles_it(lived):
    o, c = lived
    o.task(card("search flights from Kolkata to Hanoi", "failed"))
    o.task(card("book a table for two", "not_confirmed"))
    assert len(o.open_matters()) == 2
    o.task(card("please search flights Kolkata to Hanoi", "done"))
    assert [e["text"] for e in o.open_matters()] == ["book a table for two"]
    o.settle("book a table for two")
    assert o.open_matters() == []


def test_told_off_for_something_she_remembers_it_when_the_like_comes_again(lived):
    o, c = lived
    o.task(card("open the news in the browser", "done"))
    c.t += 20
    o.heard("no, you should not have closed my other tab")
    assert o.day(0)["done"] == [] and len(o.day(0)["displeased"]) == 1, "it did not go well after all"
    c.to("2026-12-22 09:00")
    block = o.prompt_block("open the cricket news in my browser")
    assert "closed my other tab" in block and "Do it differently" in block
    assert "closed my other tab" not in o.prompt_block("what is 5 plus 6")


def test_a_complaint_long_after_is_not_about_that_job(lived):
    o, c = lived
    o.task(card("open the news", "done"))
    c.t += 3600
    assert "about" not in o.heard("that's wrong")


@pytest.mark.parametrize("text,kind", [("thank you so much", "pleased"), ("that's not what I asked", "displeased"),
                                       ("open the file", None), ("what is the weather", None), ("why did you close it", "displeased"),
                                       ("don't close it", None), ("I need the wrong answers list", None)])
def test_thanks_and_complaints_are_told_apart_from_requests(lived, text, kind):
    e = lived[0].heard(text)
    assert (e or {}).get("kind") == kind


def test_nothing_secret_is_written_down(lived):
    o, _ = lived
    o.task(card("log in with password: hunter22secret and mail bob@example.com about card 4111 1111 1111 1111", "done"))
    raw = open(o.path, encoding="utf-8").read()
    for secret in ("hunter22secret", "bob@example.com", "4111 1111"):
        assert secret not in raw


def test_her_mind_gets_counts_only(lived):
    o, _ = lived
    o.task(card("write to Priya about the contract", "done"))
    o.heard("thanks")
    text = " ".join(o.mind_lines())
    assert "1 jobs" in text and "Priya" not in text


def test_a_damaged_page_does_not_stop_her(tmp_path):
    p = tmp_path / "l.json"
    p.write_text("{broken")
    o = own_life.OwnLife(str(p))
    assert o.waking() == (None, None) and o.woke()


def test_the_offer_is_answered_through_the_runtime(tmp_path, monkeypatch):
    from core.runtime import Runtime
    o = own_life.OwnLife(str(tmp_path / "l.json"))
    monkeypatch.setitem(own_life.LIFE, "it", o)
    o.task(card("search flights", "failed"))

    class Sp:
        said = []
        def busy(self): return False
        def ignoring_mic(self): return False
        def say(self, t, **k): self.said.append(t)
        def stop(self): return False
    done = []
    agent = types.SimpleNamespace(busy=False, activity="", on_say=None, handle=lambda text, **k: done.append(text) or "ok")
    rt = Runtime(agent, Sp(), show_text=lambda *a: None)
    rt.start()
    rt.offer({"source": "own_life", "key": "unfinished", "task": "search flights", "label": "flights"}, "Shall I try it again?")
    rt.submit("no thanks", "voice")
    assert o.open_matters() == [] and not done
    o.task(card("search flights", "failed"))
    rt.offer({"source": "own_life", "key": "unfinished", "task": "search flights", "label": "flights"}, "Shall I try it again?")
    rt.submit("yes please", "voice")
    end = time.time() + 2
    while not done and time.time() < end:
        time.sleep(0.01)
    assert done == ["search flights"]
