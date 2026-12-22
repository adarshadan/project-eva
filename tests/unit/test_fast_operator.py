"""Unit tests for the text-first screen operator (core/operator.py), the router (core/router.py) and the
swappable brain (core/brain.py). No Windows, no screen, no model: every one of those is a fake."""
import json

import pytest

import config
from core import brain, router
from core import operator as op


# ---- fakes ------------------------------------------------------------------------------------------
def mark(n, role, name, x, y):
    return {"n": n, "role": role, "name": name, "rect": [x - 20, y - 10, x + 20, y + 10], "x": x, "y": y}


def screen(title, marks, texts=(), window=100, fp=None):
    return {"title": title, "marks": list(marks), "texts": list(texts), "window": window,
            "rect": (0, 0, 1920, 1080), "fp": fp or f"{title}|{[m['name'] for m in marks]}|{list(texts)}"}


FORM = [mark(1, "field", "Name", 200, 100), mark(2, "field", "Email", 200, 140), mark(3, "button", "Submit", 200, 200),
        mark(4, "button", "Cancel", 300, 200), mark(5, "link", "Help", 400, 20), mark(6, "button", "Close", 900, 20)]


class FakePC:
    """A window that moves through screens as actions land; records every dispatch."""

    def __init__(self, screens, on_action=None):
        self.screens, self.i, self.calls, self.reads = list(screens), 0, [], 0
        self.on_action = on_action or (lambda pc, tool, args: None)

    def observe_text(self):
        self.reads += 1
        return self.screens[min(self.i, len(self.screens) - 1)]

    def dispatch(self, tool, args):
        self.calls.append((tool, dict(args)))
        self.on_action(self, tool, args)
        return {"ok": True}


class FakeModel:
    def __init__(self, replies):
        self.replies, self.asked = list(replies), []

    def __call__(self, prompt_text, tier):
        self.asked.append((tier, prompt_text))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


def make(pc, model, vision=None, **kw):
    vision_calls = []

    def decide(p, obs):
        vision_calls.append(p)
        return (vision or []).pop(0) if vision else json.dumps({"action": "stuck", "say": "no eyes in tests"})

    o = op.Operator(pc.dispatch, lambda crop=None: {"b64": "x", "dims": (100, 100), "marks": [], "fp": "v"},
                    decide, sleep=lambda s: None, observe_text=pc.observe_text, decide_text=model, **kw)
    o._vision_calls = vision_calls
    return o


# ---- parsing ----------------------------------------------------------------------------------------
@pytest.mark.strict_records
def test_parse_actions_reads_a_list_and_caps_it():
    raw = "<think>hmm</think>```json\n" + json.dumps({"see": "a form", "plan": ["submit"], "actions": [
        {"action": "click", "mark": 1}, {"action": "type", "text": "Adi"}, {"action": "key", "keys": "tab"},
        {"action": "type", "text": "a@b.c"}, {"action": "key", "keys": "enter"}, {"action": "key", "keys": "f5"}]}) + "```"
    env, acts = op.parse_actions(raw, batch_max=5)
    assert [a["action"] for a in acts] == ["click", "type", "key", "type", "key"]
    assert env["see"] == "a form" and env["plan"] == ["submit"]


@pytest.mark.strict_records
def test_parse_actions_accepts_one_action_and_drops_unknown_and_pixels():
    env, acts = op.parse_actions(json.dumps({"action": "click", "mark": "[3]", "point": [5, 5]}))
    assert acts == [{"action": "click", "mark": "[3]"}]
    _, acts = op.parse_actions(json.dumps({"actions": [{"action": "dance"}, {"action": "key", "keys": "esc"}]}))
    assert [a["action"] for a in acts] == ["key"]
    assert op.parse_actions("not json at all") == ({}, [])


def test_final_actions_end_the_list_and_never_follow_other_actions():
    _, acts = op.parse_actions(json.dumps({"actions": [{"action": "click", "mark": 3}, {"action": "done", "say": "x"},
                                                       {"action": "click", "mark": 4}]}))
    assert [a["action"] for a in acts] == ["click"]          # "done" after a step must be seen first
    _, acts = op.parse_actions(json.dumps({"actions": [{"action": "done", "say": "x"}, {"action": "click", "mark": 4}]}))
    assert [a["action"] for a in acts] == ["done"]
    _, acts = op.parse_actions(json.dumps({"action": "zoom", "mark": 2}))
    assert acts[0]["action"] == "look"


def test_text_prompt_lists_controls_and_asks_for_a_list():
    p = op.text_prompt("send the form", ["click [1] -- the window changed"], screen("Form", FORM), batch_max=4)
    assert "[3] button 'Submit' at 200,200" in p
    assert "1 to 4 actions" in p and '"actions"' in p
    assert "screenshot is" not in p                            # no picture in the text step


# ---- remapping and local checks -----------------------------------------------------------------------
def test_remap_follows_a_control_whose_number_changed():
    planned = screen("Form", FORM)
    now = screen("Form", [mark(1, "text", "Saved", 50, 50)] + [dict(m, n=m["n"] + 1) for m in FORM])
    assert op.remap({"action": "click", "mark": 3}, planned, now)["mark"] == 4
    gone = screen("Form", FORM[:2])
    assert op.remap({"action": "click", "mark": 3}, planned, gone) is None
    assert op.remap({"action": "key", "keys": "tab"}, planned, gone) == {"action": "key", "keys": "tab"}


def test_local_check_confirms_changes_and_flags_nothing_changed():
    before = screen("Form", FORM)
    after = screen("Form", FORM, texts=["Thank you, sent"])
    assert op.local_check({"action": "click", "expect": "Thank you"}, before, after)[0] == "confirmed"
    assert op.local_check({"action": "click"}, before, after)[0] == "changed"
    assert op.local_check({"action": "click"}, before, before)[0] == "unchanged"
    assert op.local_check({"action": "type", "text": "x"}, before, before)[0] == "unknown"
    # what was on screen already proves nothing about this click
    assert op.local_check({"action": "click", "expect": "Submit"}, before, before)[0] == "unchanged"


# ---- the router -----------------------------------------------------------------------------------------
def test_router_sends_simple_steps_to_the_fast_model_as_text():
    r = router.choose("open notepad", screen("Desktop", FORM), [], first_round=True)
    assert (r.mode, r.tier) == ("text", "fast")


@pytest.mark.parametrize("kw,mode,tier", [
    ({"text_obs": None}, "vision", "strong"),
    ({"text_obs": screen("Game", FORM[:3])}, "vision", "strong"),            # too few controls
    ({"game": True, "text_obs": screen("Game", FORM[:3])}, "vision", "strong"),   # a game nothing can read
    ({"game": True}, "text", "fast"),                                         # a game its window reads as text
    ({"zoom_pending": True}, "vision", "strong"),
    ({"text_misses": 3}, "ask", "strong"),                                    # rethinking did not help: the person
    ({"text_misses": 2}, "text", "strong"),                                   # stuck: the strong model rethinks
    ({"text_misses": 1}, "text", "fast"),
    ({"notes_changed": True}, "text", "strong"),
    ({"history": ["click [3] -- the window's controls did NOT change"]}, "text", "fast"),   # first recovery
    ({"history": ["click [3] -- the window's controls did NOT change"], "recovering": 1}, "text", "fast"),
    ({"history": ["click [3] -- the window's controls did NOT change"], "recovering": 2}, "text", "strong"),
    ({"history": ["click [3] -- the window changed, but 'Save As' is not listed -- not confirmed"]}, "text", "fast"),
    ({"goal": "find the cheapest flight to Delhi and then compare it with the train", "first_round": True},
     "text", "strong"),
    ({"router_on": False}, "text", "strong"),
])
def test_router_escalates(kw, mode, tier):
    args = {"goal": "save the file", "text_obs": screen("Notepad", FORM), "history": []}
    args.update(kw)
    goal, tobs, history = args.pop("goal"), args.pop("text_obs"), args.pop("history")
    r = router.choose(goal, tobs, history, **args)
    assert (r.mode, r.tier) == (mode, tier), r.why


# ---- the loop ---------------------------------------------------------------------------------------------
def test_a_form_is_filled_in_one_model_call_and_confirmed_in_a_second():
    sent = screen("Form", FORM, texts=["Thank you, your form was sent"])

    def land(pc, tool, args):
        if tool == "send_hotkey" and args.get("keys") == "enter":
            pc.i = 1
    pc = FakePC([screen("Form", FORM), sent], land)
    model = FakeModel([
        {"see": "a form", "actions": [{"action": "type", "mark": 1, "text": "Adi"},
                                      {"action": "type", "mark": 2, "text": "adi@example.org", "enter": True,
                                       "expect": "Thank you"}]},
        {"see": "thank you page", "actions": [{"action": "done", "say": "the page says it was sent"}]},
    ])
    o = make(pc, model)
    out = o.run("fill the form with my name and email and send it")
    assert out["ok"] and "sent" in out["result"]
    assert len(model.asked) == 2 and not o._vision_calls
    typed = [a["text"] for t, a in pc.calls if t == "type_text"]
    assert typed == ["Adi", "adi@example.org"]
    assert any("confirmed: 'Thank you'" in s for s in out["steps"])
    assert out["model_calls"]["vision"] == 0


def test_ten_step_job_needs_far_fewer_model_calls_than_actions():
    """The speed claim in numbers: a 10-action job in batches of 5 takes 3 model calls (2 to act, 1 to
    confirm), where the old loop took 11 (10 to act, 1 to confirm)."""
    state = {"n": 0}
    screens = [screen("Notepad", FORM, texts=[f"line {k}"]) for k in range(11)]

    def land(pc, tool, args):
        if tool == "send_hotkey":
            state["n"] += 1
            pc.i = state["n"]
    pc = FakePC(screens, land)
    batch = {"actions": [{"action": "key", "keys": "enter", "expect": "line"} for _ in range(5)]}
    model = FakeModel([batch, batch, {"actions": [{"action": "done", "say": "ten lines"}]}])
    o = make(pc, model)
    out = o.run("press enter ten times in notepad")
    assert out["ok"] and out["actions"] == 10
    assert len(model.asked) == 3


def test_a_planned_list_stops_when_a_step_changes_nothing():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([
        {"actions": [{"action": "click", "mark": 3}, {"action": "click", "mark": 4}]},
        {"actions": [{"action": "stuck", "say": "the button does nothing"}]},
    ])
    o = make(pc, model)
    out = o.run("submit the form")
    assert not out["ok"]
    assert [t for t, _ in pc.calls] == ["click_coords"]           # the second click was never made
    tier, prompt_text = model.asked[1]
    assert tier == "fast"                                         # the first recovery stays fast...
    assert "RECOVERY" in prompt_text and "did not react" in prompt_text   # ...with the diagnosis in hand


def test_a_stuck_job_rethinks_with_the_strong_model_then_asks_the_person_never_the_eyes():
    """Fast recovery, then the strong model rethinks with what was tried, then the person -- no screenshot."""
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([{"actions": [{"action": "click", "mark": 3}]}, {"actions": [{"action": "click", "mark": 4}]},
                       {"actions": [{"action": "click", "mark": 5}]}])
    o = make(pc, model)
    out = o.run("submit the form")
    assert [t for t, _ in model.asked] == ["fast", "fast", "strong"]
    rethink = model.asked[2][1]
    assert "YOU ARE STUCK" in rethink and "click [3]" in rethink and "DIFFERENT approach" in rethink
    assert not o._vision_calls and o.routes[-1].mode == "ask"
    assert not out["ok"] and "stuck" in out["error"] and out.get("needs_person")


def test_the_persons_answer_when_stuck_goes_into_the_job():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([{"actions": [{"action": "click", "mark": 3}]}, {"actions": [{"action": "click", "mark": 4}]},
                       {"actions": [{"action": "click", "mark": 5}]}, {"action": "done", "say": "submitted"}])
    o = make(pc, model, wait_person=lambda q: "press ctrl+enter")
    out = o.run("submit the form")
    assert out["ok"] and "press ctrl+enter" in model.asked[-1][1]


# ---- recovery (core/recovery.py) ---------------------------------------------------------------------
def test_a_failed_action_is_not_repeated_on_the_same_screen():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([{"actions": [{"action": "click", "mark": 3}]}, {"actions": [{"action": "click", "mark": 3}]},
                       {"actions": [{"action": "stuck", "say": "out of ideas"}]}])
    out = make(pc, model).run("submit the form")
    assert [t for t, _ in pc.calls] == ["click_coords"]           # the repeat was refused, not pressed
    assert any("not repeating" in s for s in out["steps"])


def test_no_review_after_a_step_that_worked():
    def land(pc, tool, args):
        pc.i = 1
    pc = FakePC([screen("Form", FORM), screen("Form", FORM, texts=["next page"])], land)
    model = FakeModel([{"actions": [{"action": "click", "mark": 3}]}, {"actions": [{"action": "done", "say": "ok"}]}])
    make(pc, model).run("submit the form")
    assert model.asked[1][0] == "fast" and "RECOVERY" not in model.asked[1][1]


def test_the_element_tree_overrules_a_tool_that_says_typing_failed():
    """Calculator, 2026-12-15: the keys arrived, the tool said they had not; the tree showed they had."""
    after = screen("Calculator", FORM, texts=["Expression is 1234 x"])
    pc = FakePC([screen("Calculator", FORM), after])

    def dispatch(tool, args):
        pc.calls.append((tool, dict(args)))
        if tool == "type_text":
            pc.i = 1
            return {"ok": False, "error": "the text did NOT reach the target window"}
        return {"ok": True}
    pc.dispatch = dispatch
    model = FakeModel([{"actions": [{"action": "type", "text": "1234*56"}]}, {"actions": [{"action": "done", "say": "ok"}]}])
    o = make(pc, model)
    out = o.run("work out 1234 times 56")
    assert out["ok"] and not o._failures
    assert model.asked[1][0] == "fast" and "RECOVERY" not in model.asked[1][1]


def test_a_dialog_the_job_opened_is_worked_in_not_pushed_back():
    """Notepad, 2026-12-15: Ctrl+S opened Save As, and the next action focused Notepad over it."""
    dialog = screen("Save as", FORM, window=200)

    def land(pc, tool, args):
        if tool == "click_coords" and pc.i == 0:
            pc.i = 1                                   # the click into Notepad lands (and pins Notepad)
        if tool == "send_hotkey" and args.get("keys") == "ctrl+s":
            pc.i = 2
    pc = FakePC([screen("Notepad", FORM, window=100), screen("Notepad", FORM, texts=["hi"], window=100), dialog],
                land)
    model = FakeModel([{"actions": [{"action": "click", "mark": 4},
                                    {"action": "key", "keys": "ctrl+s", "expect": "Save As dialog"}]},
                       {"actions": [{"action": "type", "mark": 1, "text": "test.txt", "enter": True}]},
                       {"actions": [{"action": "done", "say": "saved"}]}])
    make(pc, model).run("save it as test.txt")
    assert not [a for t, a in pc.calls if t == "focus_window" and a.get("window_handle") == 100]
    assert ("type_text", {"text": "test.txt", "window_handle": 200, "verify": False}) in pc.calls


def test_every_control_is_listed_not_just_the_first_70():
    """Chess, 2026-12-15: 64 squares and the page's controls passed 70, and ranks 1-2 were cut."""
    els = [{"role": "button", "name": f"{c}{r}", "rect": [x * 60, y * 60, x * 60 + 56, y * 60 + 56]}
           for y, r in enumerate(range(8, 0, -1)) for x, c in enumerate("abcdefgh")]
    els += [{"role": "link", "name": f"nav {i}", "rect": [1000, i * 30, 1100, i * 30 + 20]} for i in range(30)]
    marks = op.marks_from_elements(els, screen=(1920, 1080))
    assert len(marks) == 94 and {"a1", "g1"} <= {m["name"] for m in marks}
    assert "'a1'" in op.text_marks(marks)


def test_a_scroll_that_moves_nothing_is_a_failure_and_is_not_repeated():
    pc = FakePC([screen("Chess", FORM)])
    model = FakeModel([{"actions": [{"action": "scroll", "mark": 5, "direction": "down"}]},
                       {"actions": [{"action": "scroll", "mark": 5, "direction": "down"}]},
                       {"actions": [{"action": "stuck", "say": "nothing more"}]}])
    o = make(pc, model)
    out = o.run("find rank 1")
    assert [t for t, _ in pc.calls] == ["scroll"]                   # the second, identical scroll was refused
    assert "does not scroll" in model.asked[1][1]                   # the diagnosis reached the model


def test_vision_that_does_not_answer_is_retried_shorter_then_the_control_list_is_used():
    """Chess and Wordle, 2026-12-15: two full vision tries (~2.5 min of silence), then the job ended."""
    pc = FakePC([screen("Form", FORM)])
    asked = []

    def decide(p, obs, deadline=None):
        asked.append(deadline)
        raise TimeoutError("Request timed out.")
    model = FakeModel([{"actions": [{"action": "look"}]}, {"actions": [{"action": "done", "say": "from the list"}]}])
    o = op.Operator(pc.dispatch, lambda crop=None: {"b64": "x", "dims": (100, 100), "marks": [], "fp": "v"}, decide,
                    sleep=lambda s: None, observe_text=pc.observe_text, decide_text=model)
    out = o.run("check the form")
    assert asked == list(op.VISION_DEADLINES) and asked[1] < asked[0]     # once more, shorter
    assert out["ok"] and out["result"] == "from the list"
    assert o.routes[-1].mode == "text" and "vision model is not answering" in o.routes[-1].why


def test_vision_failure_with_no_usable_tree_still_ends_the_job():
    pc = FakePC([screen("Game", [mark(1, "image", "", 10, 10)])])

    def decide(p, obs, deadline=None):
        raise TimeoutError("Request timed out.")
    o = op.Operator(pc.dispatch, lambda crop=None: {"b64": "x", "dims": (100, 100), "marks": [], "fp": "v"}, decide,
                    sleep=lambda s: None, observe_text=pc.observe_text, decide_text=FakeModel([]))
    out = o.run("finish the puzzle")
    assert not out["ok"] and "did not answer" in out["error"]


def test_diagnose_names_the_cause_and_a_different_approach():
    from core import recovery
    form = screen("Save as", [mark(1, "combo box", "File name:", 700, 550), mark(2, "button", "Save", 950, 650)])
    d = recovery.diagnose({"action": "type", "mark": 1, "text": "x.txt"},
                          {"ok": False, "error": "the text did NOT reach the target window"}, form, form)
    assert "focus" in d.cause and any("click [1]" in t for t in d.try_instead)
    lst = screen("Files", [mark(1, "list item", "report.pdf", 100, 100)])
    d = recovery.diagnose({"action": "click", "mark": 1}, {"ok": True}, lst, lst)
    assert "did not react" in d.cause and any(t.startswith("double_click") for t in d.try_instead)
    other = screen("Error", FORM, window=300)
    assert "another window" in recovery.diagnose({"action": "click", "mark": 3}, {"ok": True}, lst, other).cause
    r = recovery.review(["click [3] -- confirmed: 'Next'"], [{"what": "click [4]", "cause": "c", "try": ["t1"]}])
    assert "Worked so far: click [3]" in r and "FAILED: click [4]" in r and "t1" in r


def test_a_window_with_no_structure_goes_straight_to_the_eyes():
    pc = FakePC([screen("Game", [mark(1, "image", "", 10, 10)])])
    model = FakeModel([])
    o = make(pc, model, vision=[json.dumps({"action": "done", "say": "the board is solved"})])
    out = o.run("finish the puzzle")
    assert out["ok"] and not model.asked and len(o._vision_calls) == 1


def test_fast_model_failure_is_answered_by_the_strong_one():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([RuntimeError("404 model not found"), {"actions": [{"action": "done", "say": "already done"}]}])
    o = make(pc, model)
    out = o.run("check the form")
    assert out["ok"]
    assert [t for t, _ in model.asked] == ["fast", "strong"]


def test_unreadable_fast_reply_is_asked_again_of_the_strong_model():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel(["sure, I will click it", {"actions": [{"action": "done", "say": "ok"}]}])
    out = make(pc, model).run("check the form")
    assert out["ok"] and [t for t, _ in model.asked] == ["fast", "strong"]


def test_declined_press_ends_the_job():
    pc = FakePC([screen("Shop", FORM)])
    pc.dispatch = lambda tool, args: {"ok": False, "denied": True}
    model = FakeModel([{"actions": [{"action": "click", "mark": 3}, {"action": "click", "mark": 4}]}])
    out = make(pc, model).run("buy it")
    assert not out["ok"] and out["error"].startswith("you declined")


def test_a_code_the_person_never_gave_is_not_typed():
    pc = FakePC([screen("Login", FORM)])
    model = FakeModel([{"actions": [{"action": "type", "mark": 1, "text": "482913"}]},
                       {"actions": [{"action": "stuck", "say": "needs the code"}]}])
    out = make(pc, model).run("log in")
    assert not any(t == "type_text" for t, _ in pc.calls)
    assert any("refused to type" in s for s in out["steps"])


def test_ask_person_waits_and_carries_their_answer():
    pc = FakePC([screen("Form", FORM)])
    model = FakeModel([{"actions": [{"action": "ask_person", "say": "Which email?"}]},
                       {"actions": [{"action": "done", "say": "ok"}]}])
    o = make(pc, model, wait_person=lambda q: "the work one")
    out = o.run("fill the form")
    assert out["ok"] and "the work one" in model.asked[1][1]


def test_stop_between_planned_actions():
    pc = FakePC([screen("Form", FORM)])
    stops = iter([False, False, True])
    model = FakeModel([{"actions": [{"action": "type", "mark": 1, "text": "a"},
                                    {"action": "type", "mark": 2, "text": "b"}]}])
    o = make(pc, model, should_stop=lambda: next(stops, True))
    out = o.run("fill the form")
    assert out.get("stopped") and [a["text"] for t, a in pc.calls if t == "type_text"] == ["a"]


def test_without_text_tools_the_old_loop_runs_unchanged():
    looks = []
    o = op.Operator(lambda t, a: {"ok": True}, lambda crop=None: looks.append(1) or {"b64": "x", "dims": (10, 10),
                                                                                      "marks": [], "fp": "a"},
                    lambda p, obs: json.dumps({"action": "done", "say": "fine"}), sleep=lambda s: None)
    out = o.run("anything")
    assert out["ok"] and looks == [1] and "model_calls" not in out


# ---- the brain --------------------------------------------------------------------------------------------
class FakeLLM:
    def __init__(self, fast=None, fail_fast=False):
        self.fast, self.fail_fast, self.calls = fast, fail_fast, []

    def _call_model(self, msgs, system, tools, ref=None):
        self.calls.append(ref)
        if self.fail_fast:
            raise RuntimeError("404")
        return {"content": self.fast, "provider_error": False}

    def call(self, msgs, system, tools):
        self.calls.append("chain")
        return {"content": "strong answer"}

    class thinking:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False


@pytest.fixture
def fake_llm(monkeypatch):
    from core import llm

    def install(**kw):
        f = FakeLLM(**kw)
        monkeypatch.setattr(llm, "_call_model", f._call_model)
        monkeypatch.setattr(llm, "call", f.call)
        monkeypatch.setattr(llm, "thinking", FakeLLM.thinking)
        return f
    return install


def test_brain_routes_tiers_to_models(fake_llm):
    f = fake_llm(fast="fast answer")
    b = brain.ModelBrain(fast_ref="nvidia/fast", strong_ref="")
    assert b.text("p", "fast") == "fast answer" and f.calls == ["nvidia/fast"]
    assert b.text("p", "strong") == "strong answer" and f.calls[-1] == "chain"


def test_brain_falls_back_when_the_fast_model_fails_or_is_empty(fake_llm):
    f = fake_llm(fail_fast=True)
    assert brain.ModelBrain(fast_ref="nvidia/fast", strong_ref="").text("p", "fast") == "strong answer"
    f = fake_llm(fast="  ")
    assert brain.ModelBrain(fast_ref="nvidia/fast", strong_ref="").text("p", "fast") == "strong answer"
    assert f.calls == ["nvidia/fast", "chain"]


def test_no_fast_model_means_strong_does_all(fake_llm):
    f = fake_llm(fast="never")
    assert brain.ModelBrain(fast_ref="", strong_ref="").text("p", "fast") == "strong answer"
    assert f.calls == ["chain"]


def test_brain_is_swappable():
    class Other:
        def text(self, prompt, tier="strong", system=""):
            return f"other:{tier}"
    try:
        brain.set_brain(Other())
        assert op.decide_with_brain("p", "fast") == "other:fast"
    finally:
        brain.set_brain(None)


def test_config_defaults():
    assert config.OPERATOR_TEXT_FIRST is True and 1 <= config.OPERATOR_BATCH_MAX <= 8
    assert config.OPERATOR_FAST_MODEL and "key" not in config.OPERATOR_FAST_MODEL.lower()


def test_correcting_own_typing_presses_backspace_not_an_on_screen_delete_button():
    # any app: a field, and an on-screen key named "Delete" that a click would need the person's approval for
    marks = [mark(1, "field", "Answer", 200, 100), mark(2, "button", "Enter", 200, 200),
             mark(3, "button", "Delete", 300, 200)] + FORM[3:]
    n = {"i": 0}

    def moves(pc, tool, args):
        n["i"] += 1
        pc.screens.append(screen("Puzzle", marks, texts=[f"after {n['i']}"]))
        pc.i = len(pc.screens) - 1
    pc = FakePC([screen("Puzzle", marks)], on_action=moves)
    model = FakeModel([{"actions": [{"action": "type", "mark": 1, "text": "abcd"}]},
                       {"actions": [{"action": "click", "mark": 3}]},
                       {"action": "done", "say": "fixed"}])
    out = make(pc, model).run("type the answer")
    tools = [t for t, _ in pc.calls]
    assert out["ok"] and "send_hotkey" in tools and "backspace" in str(pc.calls[-1][1]).lower()
    assert not any(t.startswith("click") and "Delete" in str(a) for t, a in pc.calls)


def test_an_on_screen_delete_is_still_a_click_when_nothing_was_typed():
    marks = [mark(1, "field", "Answer", 200, 100), mark(3, "button", "Delete", 300, 200)] + FORM[2:]
    assert op.erase_by_key({"action": "click", "mark": 3}, screen("Files", marks), None) is None
    assert op.erase_by_key({"action": "click", "mark": 3}, screen("Files", marks, window=5), 100) is None   # other window
    assert op.erase_by_key({"action": "click", "mark": 1}, screen("Files", marks), 100) is None              # not an erase key
    assert op.erase_by_key({"action": "click", "mark": 3}, screen("Files", marks), 100)["keys"] == "backspace"


def test_clicking_into_a_field_or_selecting_its_text_is_not_a_failure():
    # any app's file dialog: the caret moving into "File name" and Ctrl+A change nothing a control list shows
    dlg = screen("Save As", [mark(1, "combo box", "File name:", 300, 500), mark(2, "button", "Save", 600, 560)] + FORM[2:])
    assert op.local_check({"action": "click", "mark": 1}, dlg, dlg)[0] == "unknown"
    assert op.local_check({"action": "key", "keys": "ctrl+a"}, dlg, dlg)[0] == "unknown"
    assert op.local_check({"action": "key", "keys": "Shift + Tab"}, dlg, dlg)[0] == "unknown"
    assert op.local_check({"action": "click", "mark": 2}, dlg, dlg)[0] == "unchanged"      # a button still must react
    assert op.local_check({"action": "key", "keys": "left"}, dlg, dlg)[0] == "unchanged"   # an arrow that moved nothing


def test_a_save_as_dialog_is_filled_without_false_failures():
    dlg = [mark(1, "combo box", "File name:", 300, 500), mark(2, "button", "Save", 600, 560)] + FORM[2:]

    def saves(pc, tool, args):
        if tool == "click_element" or tool == "click_coords":
            if "Save" in str(args) and "File name" not in str(args):
                pc.screens.append(screen("saved.txt - Editor", FORM))
                pc.i = len(pc.screens) - 1
    pc = FakePC([screen("Save As", dlg)], on_action=saves)
    model = FakeModel([{"actions": [{"action": "click", "mark": 1}, {"action": "key", "keys": "ctrl+a"},
                                    {"action": "type", "mark": 1, "text": "C:\\\\x\\\\saved.txt"},
                                    {"action": "click", "mark": 2}]},
                       {"action": "done", "say": "saved"}])
    o = make(pc, model)
    out = o.run("save the file as saved.txt")
    assert out["ok"] and not o._failures and len(model.asked) == 2


def test_typing_reads_the_field_first_and_checks_it_afterwards():
    # any app: a one-line field already holding other text is REPLACED (select all first), and checked after
    def field(value):
        m = mark(1, "combo box", "File name:", 300, 500)
        m["state"] = f"value: {value}"
        return [m, mark(2, "button", "Save", 600, 560)] + FORM[2:]
    held = {"v": "old name.txt"}

    def keys(pc, tool, args):
        if tool == "type_text":
            held["v"] = args["text"] if pc.selected else held["v"] + args["text"]
        pc.selected = tool == "send_hotkey" and args.get("keys") == "ctrl+a"
        pc.screens.append(screen("Save As", field(held["v"])))
        pc.i = len(pc.screens) - 1
    pc = FakePC([screen("Save As", field(held["v"]))], on_action=keys)
    pc.selected = False
    model = FakeModel([{"actions": [{"action": "type", "mark": 1, "text": "C:\\x\\new.txt"}]},
                       {"action": "done", "say": "named"}])
    o = make(pc, model)
    out = o.run("name the file new.txt")
    assert out["ok"] and held["v"] == "C:\\x\\new.txt", held
    assert "the field now holds" in model.asked[-1][1]


def test_text_already_in_the_field_is_not_typed_again_and_a_wrong_value_is_a_failure():
    m = mark(1, "field", "City", 300, 100)
    m["state"] = "value: Asansol"
    before = screen("Form", [m] + FORM[1:])
    o = make(FakePC([before]), FakeModel([]))
    said, r = __import__("core.executor", fromlist=["x"]).run_one(o.executor, {"action": "type", "mark": 1, "text": "asansol"}, before, o._read_for)
    assert r.get("already") and "already holds" in said
    m2 = dict(m, state="value: Asansolx")
    after = screen("Form", [m2] + FORM[1:])
    assert op.local_check({"action": "type", "mark": 1, "text": "Durgapur"}, before, after)[0] == "unchanged"
    assert op.local_check({"action": "type", "mark": 1, "text": "Asansolx"}, before, after)[0] == "confirmed"


def test_revealing_a_menu_tab_or_panel_the_goal_does_not_need_is_not_progress():
    menus = [mark(1, "menu item", "Edit", 50, 10), mark(2, "menu item", "File", 20, 10),
             mark(3, "document", "Text editor", 400, 300)] + FORM[3:]
    s = screen("Untitled - Editor", menus)
    goal = "type 'The answer is 42' and save it as answer.txt"
    assert op.off_goal({"action": "click", "mark": 1}, s, goal) == "Edit"
    assert op.off_goal({"action": "click", "mark": 3}, s, goal) is None              # the editing area
    assert op.off_goal({"action": "click", "mark": 2}, s, "open the File menu") is None
    assert op.off_goal({"action": "click", "mark": 1}, s, "use the edit menu to undo") is None
    assert op.off_goal({"action": "click", "mark": 2}, s, goal, plan=["File > Save As, name answer.txt"]) is None
    tabs = [mark(1, "tab item", "Layout", 50, 10), mark(2, "button", "Select QP-118", 300, 300)] + FORM[2:]
    assert op.off_goal({"action": "click", "mark": 1}, screen("Docs", tabs), goal) == "Layout"   # any panel
    assert op.off_goal({"action": "click", "mark": 2}, screen("Docs", tabs), goal) is None        # a button DOES


def test_opening_an_unasked_menu_counts_as_no_progress():
    menus = [mark(1, "menu item", "Edit", 50, 10), mark(3, "document", "Text editor", 400, 300)] + FORM[2:]
    n = {"i": 0}

    def opens(pc, tool, args):
        n["i"] += 1
        pc.screens.append(screen("Untitled - Editor", menus, texts=[f"menu open {n['i']}"]))
        pc.i = len(pc.screens) - 1
    pc = FakePC([screen("Untitled - Editor", menus)], on_action=opens)
    model = FakeModel([{"actions": [{"action": "click", "mark": 1}]}, {"action": "done", "say": "x"}])
    o = make(pc, model)
    o.run("type 'hello' into the editor")
    assert o._text_misses == 1 and "NOT progress" in model.asked[-1][1]


@pytest.mark.parametrize("nxt", [{"action": "type", "text": "crane"}, {"action": "key", "keys": "enter"}])
def test_a_click_that_only_leads_to_typing_is_not_judged_alone(nxt):
    """2026-12-22 14:19: the file-name box of Save As already had the cursor, the click changed nothing, and the name
    and the Save after it were thrown away; the same with a tile on a Wordle board."""
    marks = [mark(1, "combo box", "File name:", 200, 100), mark(2, "button", "Save", 200, 200)] + FORM[2:]
    pc = FakePC([screen("Save as", marks)])
    o = make(pc, FakeModel([{"actions": [{"action": "click", "mark": 1}, nxt]}]
                           + [{"action": "stuck", "say": "enough"}] * 6))
    o.run("save it")
    assert any(t in ("type_text", "send_hotkey", "type_into", "press_key") for t, _ in pc.calls), pc.calls


def test_a_prediction_that_came_true_is_told_as_confirmed():
    """2026-12-22 14:28: Save closed its dialog exactly as predicted; the history said "not confirmed"."""
    dlg = screen("Save as", [mark(1, "combo box", "File name:", 200, 100), mark(2, "button", "Save", 200, 200)] + FORM[2:], window=7)
    done = screen("list.txt - Notepad", FORM, window=100)

    def act(pc, tool, args):
        pc.i = 1
    pc = FakePC([dlg, done], act)
    m = FakeModel([{"actions": [{"action": "click", "mark": 2, "expect": [{"change": "window_closes"}]}]},
                   {"action": "done", "say": "saved"}])
    o = make(pc, m)
    r = o.run("save it")
    told = m.asked[1][1]
    assert r["ok"] and "as predicted" in told and "not confirmed" not in told.split("GOAL")[-1], told[-900:]


def _named(value):
    return dict(mark(1, "combo box", "File name:", 200, 100), state=f"value: {value}" if value else "")


def test_text_after_a_click_on_a_box_replaces_what_it_holds():
    """2026-12-22 14:41: the plan clicked the file name and typed without naming the box: 'shirts.txteva-lunch-test-2.txt'."""
    boxes = screen("Save as", [_named("shirts.txt")] + FORM[1:])
    held = op.field_value(boxes["marks"][0])
    pc = FakePC([boxes])
    o = make(pc, FakeModel([{"actions": [{"action": "click", "mark": 1}, {"action": "type", "text": "list.txt"}]}]
                           + [{"action": "stuck", "say": "enough"}] * 6))
    o.run("save it as list.txt")
    tools = [(t, a.get("keys") or a.get("text")) for t, a in pc.calls]
    assert held and ("send_hotkey", "ctrl+a") in tools, (held, tools)
    assert tools.index(("send_hotkey", "ctrl+a")) < tools.index(("type_text", "list.txt"))


def test_the_persons_answer_is_used_not_asked_for_again():
    """2026-12-22 14:42: stuck, answered, and stuck again at once with the same question."""
    asked = []
    pc = FakePC([screen("Form", FORM)])
    m = FakeModel([{"action": "done", "say": "done"}] * 3)
    o = make(pc, m, wait_person=lambda q: asked.append(q) or "press Submit")
    o.score.best_since_progress = o.score.total + 100
    o._recovering = 2
    run = o._ask_when_stuck("send it", [], [], [])
    assert run is None and len(asked) == 1 and not o.score.dropped() and o._recovering == 0
