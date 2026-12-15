"""Unit tests for the chess board found from pixels (core/locate.py), display scaling, the screen_map tool's
map, and the operator's canvas-click check: a click that changed nothing where it landed is a miss, is
diagnosed, and is not repeated. Synthetic pictures only: no screen, no model."""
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


def page_with_board(x0=300, y0=120, sq=56, pieces=(("a1", "light"), ("g1", "light"), ("g8", "dark"),
                                                   ("f7", "dark"), ("h2", "light"))):
    """A 1280x800 'browser page': a header, some text-like bars, and a board with a few pieces."""
    img = Image.new("RGB", (1280, 800), (250, 250, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1280, 60), fill=(40, 44, 52))
    for i in range(6):
        d.rectangle((900, 150 + i * 40, 1200, 162 + i * 40), fill=(90, 90, 90))
    d.rectangle((x0 - 2, y0 - 2, x0 + 8 * sq + 1, y0 + 8 * sq + 1), outline=(51, 51, 51), width=2)
    for r in range(8):
        for c in range(8):
            col = (181, 136, 99) if (r + c) % 2 else (240, 217, 181)
            d.rectangle((x0 + c * sq, y0 + r * sq, x0 + (c + 1) * sq - 1, y0 + (r + 1) * sq - 1), fill=col)
    for name, tone in pieces:
        c, r = "abcdefgh".index(name[0]), 8 - int(name[1])
        cx, cy = x0 + c * sq + sq // 2, y0 + r * sq + sq // 2
        if tone == "outline":                  # a Unicode white piece: an outline, the square shows through
            d.ellipse((cx - sq * 0.3, cy - sq * 0.35, cx + sq * 0.3, cy + sq * 0.35), outline=(0, 0, 0), width=3)
            continue
        fill = (255, 255, 255) if tone == "light" else (10, 10, 10)
        d.ellipse((cx - sq * 0.3, cy - sq * 0.35, cx + sq * 0.3, cy + sq * 0.35), fill=fill, outline=(0, 0, 0), width=2)
    return img


# ---- display scaling --------------------------------------------------------------------------------------
def test_dpi_factor():
    assert L.dpi_factor(1920, 1080, (1920, 1080)) == 1.0
    assert L.dpi_factor(1920, 1080, (1536, 864)) == pytest.approx(0.8)      # 125 %, an unaware process
    assert L.dpi_factor(800, 600, (1920, 1080)) == 1.0                      # a crop: not a uniform scale


# ---- the board, from pixels --------------------------------------------------------------------------------
def test_finds_a_board_on_a_busy_page_and_names_its_squares():
    board = L.find_board(page_with_board())
    assert board is not None
    x0, y0, sq = board
    assert abs(x0 - 300) <= 2 and abs(y0 - 120) <= 2 and abs(sq - 56) <= 1
    squares = L.board_squares(board)
    assert abs(squares["a1"][0] - 328) <= 2 and abs(squares["a1"][1] - (120 + 7 * 56 + 28)) <= 2
    assert abs(squares["h8"][0] - (300 + 7 * 56 + 28)) <= 2 and abs(squares["h8"][1] - 148) <= 2


def test_reads_which_squares_hold_a_piece():
    img = page_with_board()
    assert L.occupancy(img, L.find_board(img)) == {"a1": "light piece", "g1": "light piece", "h2": "light piece",
                                                   "g8": "dark piece", "f7": "dark piece"}
    img = page_with_board(pieces=(("e4", "outline"), ("d5", "dark")))
    assert L.occupancy(img, L.find_board(img)) == {"e4": "piece", "d5": "dark piece"}


def test_no_board_on_a_page_without_one_and_boards_of_other_sizes():
    img = Image.new("RGB", (1280, 800), (250, 250, 250))
    ImageDraw.Draw(img).rectangle((100, 100, 600, 500), fill=(30, 120, 200))
    assert L.find_board(img) is None
    for x0, y0, sq in ((40, 70, 40), (600, 200, 70)):
        b = L.find_board(page_with_board(x0, y0, sq, pieces=()))
        assert b and abs(b[0] - x0) <= 2 and abs(b[1] - y0) <= 2 and abs(b[2] - sq) <= 1, (x0, y0, sq, b)


def test_screen_map_lists_squares_and_converts_a_cell_without_a_screen(monkeypatch):
    monkeypatch.setattr(L, "template_dir", lambda: "no-such-folder")
    img = page_with_board()
    out = L.screen_map(img=img, origin=(0, 0), grid=False, window=-1)
    sq = out["board"]["squares"]
    assert abs(sq["a1"]["x"] - 328) <= 2 and sq["a1"]["piece"] == "light piece" and "piece" not in sq["e4"]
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


def frame(img, fp, squares=None):
    return {"b64": "x", "dims": img.size, "scale": 1.0, "origin": (0, 0), "marks": [], "fp": fp, "image": img,
            "image_origin": (0, 0), "squares": squares, "pieces": {}, "grid": None, "dpi": 1.0, "title": "Chess",
            "window": 1}


def _squares(img):
    return {n: (int(x), int(y)) for n, (x, y) in L.board_squares(L.find_board(img)).items()}


def test_a_square_is_clicked_at_its_exact_centre():
    img = page_with_board()
    sq = _squares(img)
    moved = img.copy()
    ImageDraw.Draw(moved).rectangle((sq["a1"][0] - 20, sq["a1"][1] - 20, sq["a1"][0] + 20, sq["a1"][1] + 20),
                                    outline=(0, 170, 0), width=4)     # the square is highlighted: selected
    o, st = _vision_operator([frame(img, "f0", sq), frame(moved, "f1", sq)],
                             [{"action": "click", "square": "a1"}, {"action": "done", "say": "selected"}])
    out = o.run("select the rook")
    assert out["ok"]
    assert (st["calls"][0][1]["x"], st["calls"][0][1]["y"]) == sq["a1"]
    assert 'give "square": "e2"' in st["prompts"][0]


def test_a_click_that_changes_nothing_where_it_landed_is_caught_and_not_repeated():
    """Chess, 2026-12-15: a click on an empty square; only the status line changed."""
    img = page_with_board()
    sq = _squares(img)
    status = img.copy()
    ImageDraw.Draw(status).text((900, 600), "Select one of your pieces first.", fill=(0, 0, 0))
    o, st = _vision_operator([frame(img, "f0", sq), frame(status, "f1", sq), frame(status, "f1", sq)],
                             [{"action": "click", "square": "e4"}, {"action": "click", "square": "e4"},
                              {"action": "stuck", "say": "no idea"}])
    out = o.run("move the rook")
    assert [t for t, _ in st["calls"]].count("click_coords") <= 1 and len(st["calls"]) == 1   # not clicked again
    assert any("did NOT change" in s and "elsewhere" in s for s in out["steps"] if isinstance(s, str)) \
        or "elsewhere" in st["prompts"][1]
    assert "PIECE's own square" in st["prompts"][1]
    assert "not repeating" in st["prompts"][2]


def test_the_click_tool_saying_nothing_changed_counts_as_a_miss():
    img = page_with_board()
    o, st = _vision_operator([frame(img, "f0"), frame(img, "f0")],
                             [{"action": "click", "point": [500, 500]}, {"action": "stuck", "say": "x"}],
                             dispatch_result={"ok": True, "screen_changed": False})
    o.run("click it")
    assert o._failures and "changed nothing there" in o._failures[0]["cause"]
