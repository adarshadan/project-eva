"""Unit tests for the operator's canvas-click check (a click that changed nothing where it landed is a miss,
is diagnosed, and is not repeated), display scaling, and the screen_map tool's map. Generic: a canvas with
no controls, no game or app known. Synthetic pictures only: no screen, no model."""
import json
import sys

import pytest

# conftest.py stands an empty "PIL" in for machines without it; these tests need the real one (and
# numpy and OpenCV), and are skipped where they are not installed.
for _n in ("PIL", "PIL.Image"):
    if _n in sys.modules and not getattr(sys.modules[_n], "__file__", None):
        del sys.modules[_n]
np = pytest.importorskip("numpy")
pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")

from core import locate as L  # noqa: E402
from core import operator as op  # noqa: E402


def canvas_page():
    """A 1280x800 page with a canvas of coloured shapes and no controls."""
    img = Image.new("RGB", (1280, 800), (250, 250, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1280, 60), fill=(40, 44, 52))
    d.rectangle((300, 120, 748, 568), fill=(220, 220, 200))
    for i, (x, y) in enumerate(((340, 160), (520, 300), (640, 480))):
        d.ellipse((x - 25, y - 25, x + 25, y + 25), fill=(200, 40 + 60 * i, 40))
    return img


# ---- display scaling --------------------------------------------------------------------------------------
def test_dpi_factor():
    assert L.dpi_factor(1920, 1080, (1920, 1080)) == 1.0
    assert L.dpi_factor(1920, 1080, (1536, 864)) == pytest.approx(0.8)      # 125 %, an unaware process
    assert L.dpi_factor(800, 600, (1920, 1080)) == 1.0                      # a crop: not a uniform scale


def test_screen_map_gives_a_cell_its_click_point_without_a_screen(monkeypatch):
    monkeypatch.setattr(L, "template_dir", lambda: "no-such-folder")
    img = canvas_page()
    out = L.screen_map(img=img, origin=(0, 0), grid=False, window=-1)
    assert out["ok"] and "board" not in out
    cell = L.screen_map(cell="B2", img=img, origin=(10, 20), grid=False)
    g = L.make_grid(img.width, img.height)
    assert cell["ok"] and (cell["x"], cell["y"]) == L.Grid(img.width, img.height, g.cols, g.rows, (10, 20)).point("B2")


# ---- in the operator's screenshot loop ------------------------------------------------------------------
def _vision_operator(frames, replies, dispatch_result=None):
    state = {"i": 0, "calls": [], "prompts": []}

    def observe(crop=None):
        f = frames[min(state["i"], len(frames) - 1)]
        state["i"] += 1
        return f

    def decide(p, obs, deadline=None):
        state["prompts"].append(p)
        return json.dumps(replies.pop(0))

    def dispatch(tool, args):
        state["calls"].append((tool, dict(args)))
        return dict(dispatch_result or {"ok": True})
    return op.Operator(dispatch, observe, decide, sleep=lambda s: None), state


def frame(img, fp):
    g = L.make_grid(img.width, img.height)
    return {"b64": "x", "dims": img.size, "scale": 1.0, "origin": (0, 0), "marks": [], "fp": fp, "image": img,
            "image_origin": (0, 0), "grid": g.as_dict(), "dpi": 1.0, "title": "Canvas", "window": 1}


def test_a_cell_is_clicked_at_its_centre_and_a_change_there_counts():
    img = canvas_page()
    g = L.make_grid(img.width, img.height)
    x, y = g.point("F4")
    moved = img.copy()
    ImageDraw.Draw(moved).rectangle((x - 20, y - 20, x + 20, y + 20), outline=(0, 170, 0), width=4)
    o, st = _vision_operator([frame(img, "f0"), frame(moved, "f1")],
                             [{"action": "click", "cell": "F4"}, {"action": "done", "say": "selected"}])
    out = o.run("select the shape")
    assert out["ok"] and (st["calls"][0][1]["x"], st["calls"][0][1]["y"]) == (x, y)
    assert not o._failures


def test_a_click_that_changes_nothing_where_it_landed_is_caught_and_not_repeated():
    """A canvas, 2026-12-15: a click on an empty spot; only a status line elsewhere changed."""
    img = canvas_page()
    status = img.copy()
    ImageDraw.Draw(status).text((900, 600), "Select something first.", fill=(0, 0, 0))
    o, st = _vision_operator([frame(img, "f0"), frame(status, "f1"), frame(status, "f1")],
                             [{"action": "click", "cell": "C3"}, {"action": "click", "cell": "C3"},
                              {"action": "stuck", "say": "no idea"}])
    o.run("pick the shape")
    assert len(st["calls"]) == 1                                         # the miss was not clicked again
    assert "elsewhere" in st["prompts"][1] and "choose the first thing first" in st["prompts"][1]
    assert "not repeating" in st["prompts"][2]


def test_the_click_tool_saying_nothing_changed_counts_as_a_miss():
    img = canvas_page()
    o, st = _vision_operator([frame(img, "f0"), frame(img, "f0")],
                             [{"action": "click", "point": [500, 500]}, {"action": "stuck", "say": "x"}],
                             dispatch_result={"ok": True, "screen_changed": False})
    o.run("click it")
    assert o._failures and "changed nothing there" in o._failures[0]["cause"]
    assert any("grid cell" in s for s in o._failures[0]["try"])
