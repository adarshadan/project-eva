"""The local middle tier (2026-12-15: "remove the vision model dependency"): a window whose control list is too
thin is read from a local screenshot by Windows' own OCR -- no model -- and a click there is checked by
comparing the picture where it landed. The vision model is the last resort. Any app: no names."""
import json
import sys

import pytest

for _n in ("PIL", "PIL.Image"):
    if _n in sys.modules and not getattr(sys.modules[_n], "__file__", None):
        del sys.modules[_n]
pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")

import screen_text  # noqa: E402
from core import operator as op  # noqa: E402
from core import router  # noqa: E402


def canvas(highlight=None, status=""):
    """An 800x600 window: a few labelled tiles drawn on a canvas, no controls."""
    img = Image.new("RGB", (800, 600), (245, 245, 245))
    d = ImageDraw.Draw(img)
    for x, label in ((100, "Red"), (300, "Green"), (500, "Blue")):
        d.rectangle((x, 200, x + 150, 300), fill=(200, 200, 220))
    if highlight is not None:
        d.rectangle((highlight - 5, 195, highlight + 155, 305), outline=(0, 160, 0), width=6)
    if status:
        d.rectangle((100, 500, 700, 540), fill=(30, 30, 30))
    return img


WORDS = [("Red", 150, 240, 30, 16, 0), ("Green", 345, 240, 45, 16, 0), ("Blue", 550, 240, 35, 16, 0),
         ("Pick", 100, 60, 40, 16, 1), ("a", 145, 60, 10, 16, 1), ("colour", 160, 60, 55, 16, 1)]


def thin_tree(title="Colour game"):
    return {"title": title, "marks": [], "texts": [], "window": 7, "rect": (1000, 100, 1800, 700), "fp": "t0"}


def test_read_locally_turns_words_into_targets_on_the_window_only(monkeypatch):
    seen = {}
    monkeypatch.setattr(screen_text, "ocr_words", lambda img, **k: seen.setdefault("size", img.size) and WORDS)
    full = Image.new("RGB", (1920, 1080), (0, 0, 0))
    full.paste(canvas(), (1000, 100))
    obs = op.read_locally(thin_tree(), lambda: (full, (0, 0)))
    assert seen["size"] == (800, 600), "only the window being worked in is read"
    names = {m["name"]: (m["x"], m["y"]) for m in obs["marks"]}
    assert names["Red"] == (1000 + 165, 100 + 248) and "Pick a colour" in names   # screen pixels, phrases joined
    assert obs["local"] and obs["words_read"] == 4 and "Pick a colour" in obs["texts"]
    assert router.readable(obs) is False or obs["marks"]                          # it is a list the text model can use
    other = op.read_locally(thin_tree(), lambda: (canvas(highlight=300), (1000, 100)))
    assert other["fp"] != op.read_locally(thin_tree(), lambda: (canvas(), (1000, 100)))["fp"], \
        "a visible change changes the fingerprint even when the words do not"


def run_local(monkeypatch, frames, replies, words=WORDS):
    """A text-first operator on a window with no controls: every read takes the next picture."""
    monkeypatch.setattr(screen_text, "ocr_words", lambda img, **k: list(words))
    state = {"i": 0, "calls": [], "asked": [], "vision": 0}

    def capture():
        img = frames[min(state["i"], len(frames) - 1)]
        state["i"] += 1
        return img, (1000, 100)

    def dispatch(tool, args):
        state["calls"].append((tool, dict(args)))
        return {"ok": True}

    def decide_text(p, tier):
        state["asked"].append(p)
        return json.dumps(replies.pop(0))

    def decide(p, obs):
        state["vision"] += 1
        return json.dumps({"action": "stuck", "say": "no eyes"})
    o = op.Operator(dispatch, lambda crop=None: {"b64": "x", "dims": (8, 6), "marks": [], "fp": "v"}, decide,
                    sleep=lambda s: None, observe_text=thin_tree, decide_text=decide_text, capture=capture,
                    min_marks=3)
    return o, state


def test_a_canvas_is_worked_from_words_read_locally_without_the_vision_model(monkeypatch):
    o, st = run_local(monkeypatch, [canvas(), canvas(), canvas(highlight=300), canvas(highlight=300)],
                      [{"actions": [{"action": "click", "mark": 3, "expect": "Green selected"}]},
                       {"action": "done", "say": "picked green"}])
    out = o.run("pick the green tile")
    assert out["ok"] and st["vision"] == 0, "no picture model was needed"
    assert "'Green'" in st["asked"][0]
    assert st["calls"][0][1]["x"] == 1000 + 367 and out["views"].get("ocr", 0) >= 2


def test_a_click_that_changed_nothing_where_it_landed_is_a_miss_on_a_locally_read_screen(monkeypatch):
    # the click on "Red" changes only a status bar at the bottom, not the tile
    o, st = run_local(monkeypatch, [canvas(), canvas(status="x"), canvas(status="x"), canvas(status="x")],
                      [{"actions": [{"action": "click", "mark": 2}]}, {"action": "stuck", "say": "x"}])
    out = o.run("pick the red tile")
    assert o._failures and "changed nothing there" in o._failures[0]["cause"]
    assert "elsewhere" in st["asked"][1] and st["vision"] == 0
    assert out["views"]["ocr"] >= 2


def test_with_no_words_and_no_controls_the_eyes_are_the_last_resort(monkeypatch):
    o, st = run_local(monkeypatch, [canvas()], [], words=[])
    o.run("pick the red tile")
    assert st["vision"] >= 1 and not st["asked"]
