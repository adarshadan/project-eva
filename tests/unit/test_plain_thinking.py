"""2026-12-22, a word game on a web page. "Eva is going crazy just playing a simple game!", "crazy overthinking". Nothing
here knows any game: she reads a screen that has finished changing, keeps what she worked out, and thinks briefly."""
import types

import pytest

import command_policy
import config
import desktop_control as dc
import system_tools
from core import brain, llm, names
from core import operator as op
from test_fast_operator import FORM, FakeModel, FakePC, make, mark, screen


def test_letters_pressed_one_by_one_are_one_text_and_the_enter_is_kept():
    acts = [{"action": "key", "keys": k, "expect": [{"change": "unknown"}]} for k in "crane"] + [{"action": "key", "keys": "enter"}]
    _, got = op.parse_actions(op.json.dumps({"actions": acts}), 5)
    assert [(a["action"], a.get("text") or a.get("keys")) for a in got] == [("type", "crane"), ("key", "enter")]
    _, got = op.parse_actions('{"actions":[{"action":"key","keys":"a","times":3},{"action":"key","keys":"tab"},'
                              '{"action":"type","mark":2,"text":"x"},{"action":"type","text":"y"}]}', 5)
    assert [a["action"] for a in got] == ["key", "key", "type", "type"]


def test_she_plans_from_a_screen_that_has_finished_changing():
    """Five results came one after another; the next step was decided on the first."""
    parts = [screen("Quiz", [mark(i, "button", f"part {i}" + (" done" if i <= n else ""), 100 * i, 50) for i in range(1, 7)])
             for n in range(0, 7)]

    class Slow(FakePC):
        def observe_text(self):
            if self.calls and self.i < 6:
                self.i += 1
            return super().observe_text()
    m = FakeModel([{"actions": [{"action": "key", "keys": "enter"}]}, {"action": "done", "say": "all six"}])
    make(Slow(parts), m).run("answer it")
    assert "part 6 done" in m.asked[1][1]


def test_a_choice_gets_time_to_think_and_ordinary_steps_do_not():
    m = FakeModel([{"facts": ["not a 3"], "action": "think"}, {"actions": [{"action": "click", "mark": 3}]},
                   {"action": "done", "say": "ok"}])
    pc = FakePC([screen("Form", FORM), screen("Sent", FORM)], lambda pc, t, a: setattr(pc, "i", 1))
    make(pc, m).run("choose")
    assert [t for t, _ in m.asked][1] == "hard" and "not a 3" in m.asked[1][1] and pc.calls


def test_thinking_that_was_cut_off_is_finished_not_begun_again(monkeypatch):
    asked = []

    def one(msgs, system, ref):
        asked.append(msgs[-1]["content"])
        if len(asked) == 1:
            return {"content": "", "runaway": "thought for too long", "thought": "It cannot be 3 because of rule 2. " * 20}
        return {"content": '{"action":"done"}'}
    monkeypatch.setattr(llm, "ask_one", one)
    assert brain.ModelBrain(fast_ref="a/x", strong_ref="").text("Q", "fast") == '{"action":"done"}'
    assert "It cannot be 3" in asked[1] and "Do not start over" in asked[1] and len(asked) == 2


def test_the_limits_on_thinking(monkeypatch):
    seen = []
    real = llm.thinking
    monkeypatch.setattr(llm, "thinking", lambda e, s: seen.append((e, s)) or real(e, s))
    monkeypatch.setattr(llm, "ask_one", lambda *a: {"content": "x"})
    monkeypatch.setattr(llm, "call", lambda *a: {"content": "x"})
    b = brain.ModelBrain(fast_ref="a/x", strong_ref="a/y")
    for tier in ("fast", "strong", "hard"):
        b.text("p", tier)
    assert [s for _, s in seen] == [9, 22, 60]
    p = op.text_prompt("g", [], screen("Form", FORM))
    assert "Think SHORT" in p and "Score" not in p


def test_text_shown_in_another_dress_has_arrived(monkeypatch):
    monkeypatch.setattr(dc.time, "sleep", lambda s: None)
    now = {"text": "Expression is 2,450 \u00d7 1.18="}
    monkeypatch.setattr(dc, "read_window_text", lambda h: now)
    assert dc._verify_typed("2450*1.18=", 5, "Expression is 0", "typewrite", True)["verified"]
    dc._TYPE_SCREEN["before"] = None
    assert not dc._verify_typed("9999*7", 5, "Expression is 0", "typewrite", True)["ok"]


def test_documents_means_the_folder_the_person_sees(monkeypatch, tmp_path):
    home, cloud = tmp_path / "me", tmp_path / "me" / "OneDrive" / "Documents"
    (home / "Documents").mkdir(parents=True)
    cloud.mkdir(parents=True)
    (home / "Documents" / "old.txt").write_text("x")
    monkeypatch.setattr(system_tools.os.path, "expanduser", lambda p: p.replace("~", str(home), 1))
    monkeypatch.setattr(system_tools, "shell_folder", lambda n: str(cloud) if n.lower() == "documents" else None)
    r = system_tools._resolve
    assert r("Documents/list.txt") == str(cloud / "list.txt") == r(str(home / "Documents" / "list.txt"))
    assert r("Documents") == str(cloud) and r(str(home / "Documents" / "old.txt")) == str(home / "Documents" / "old.txt")
    assert r("Downloads/a") == str(home / "Downloads" / "a") and r("/tmp/z") == "/tmp/z"


@pytest.mark.parametrize("cmd,free", [("cmd /c echo %USERPROFILE%", True), ("echo hi", True), ("cmd /c del x", False), ("cmd", False),
                                      ("cmd /k echo", False)])
def test_printing_needs_no_approval(cmd, free):
    argv, err = command_policy.parse(cmd)
    assert not err and command_policy.is_read_only(argv) is free


def test_no_name_is_built_in(tmp_path):
    n = names.Names(path=str(tmp_path / "n.json"))
    assert not n.words and not n.misheard and n.put_right("open the cloud desktop") == ("open the cloud desktop", [])
    n.written("Done. It's already open, so I brought Claude to the front.")
    assert n.put_right("close this clot code window")[0] == "close this Claude code window"
