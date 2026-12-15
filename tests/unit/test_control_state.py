"""A control's state (selected, checked, focused, a field's value) is read from the standard accessibility
properties, shown to the model and part of the before/after check -- for any app. Grocery scenario
2026-12-15: a radio button that WAS selected by a click looked unchanged (only names and places were
compared), the click was failed three times, and the wrong option was then chosen "to make progress"."""
import structure
from core import operator as op
from core import recovery


class FakeElement:
    """Stands in for a UI Automation element: GetCachedPropertyValue(property id)."""
    def __init__(self, **props):
        self.props = props

    def GetCachedPropertyValue(self, pid):
        if pid not in self.props:
            raise OSError("not cached")
        return self.props[pid]


def test_state_reads_only_patterns_the_control_has():
    S = structure
    radio = FakeElement()
    radio.props = {S.P_HAS_SELITEM: True, S.P_SELECTED: True, S.P_HAS_TOGGLE: False, S.P_TOGGLE: 2,
                   S.P_FOCUSED: False}
    assert S._state(radio, "radio button", "Evening") == "selected"
    box = FakeElement()
    box.props = {S.P_HAS_TOGGLE: True, S.P_TOGGLE: 1, S.P_FOCUSED: True}
    assert S._state(box, "check box", "Agree") == "checked, focused"
    plain = FakeElement()
    plain.props = {S.P_HAS_TOGGLE: False, S.P_TOGGLE: 2, S.P_HAS_EXPAND: False, S.P_EXPAND: 3}
    assert S._state(plain, "button", "OK") == "", "an unsupported pattern's default is not a state"
    field = FakeElement()
    field.props = {S.P_HAS_VALUE: True, S.P_VALUE: "  Salt   Lake ", S.P_PASSWORD: False}
    assert S._state(field, "field", "City") == "value: Salt Lake"
    secret = FakeElement()
    secret.props = {S.P_HAS_VALUE: True, S.P_VALUE: "hunter2", S.P_PASSWORD: True}
    assert S._state(secret, "field", "Password") == "", "a password is never read"
    item = FakeElement()
    item.props = {S.P_HAS_VALUE: True, S.P_VALUE: "notes.txt"}
    assert S._state(item, "list item", "notes.txt") == "", "values only for input controls"


def els(evening_state=""):
    return [{"role": "radio button", "name": "Morning slot", "rect": [10, 100, 200, 120],
             "state": "" if evening_state else "selected"},
            {"role": "radio button", "name": "Evening slot", "rect": [10, 130, 200, 150], "state": evening_state},
            {"role": "button", "name": "Continue", "rect": [10, 200, 120, 230]}]


def test_the_state_is_shown_and_part_of_the_check():
    before = op.marks_from_elements(els())
    after = op.marks_from_elements(els("selected"))
    assert "[1] radio button 'Morning slot' (selected)" in op.mark_list(before)
    assert "'Evening slot' (selected) at" in op.text_marks(after)
    fp = lambda m: [(x["role"], x["name"], tuple(x["rect"]), x.get("state", "")) for x in m]  # noqa: E731
    assert fp(before) != fp(after), "selecting an option is a change the check can see"


def test_clicking_what_is_already_selected_says_so_and_points_back_to_the_goal():
    marks = op.marks_from_elements(els("selected"))
    obs = {"marks": marks, "fp": "a"}
    d = recovery.diagnose({"action": "click", "mark": 2}, {"ok": True}, obs, dict(obs))
    assert "already selected" in d.cause and any("re-read the GOAL" in t for t in d.try_instead)
    text = recovery.review(["click [2] -- the window's controls did NOT change"],
                           [{"what": "click [2]", "cause": d.cause, "try": d.try_instead}],
                           goal="choose the evening delivery slot, then continue")
    assert "Re-read the GOAL: choose the evening delivery slot" in text
    assert "never pick a different option" in text
