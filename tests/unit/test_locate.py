"""The local locator (core/locate.py): the model says WHAT to press, the PC works out WHERE -- the grid, a
control's name, words by OCR, a known picture by template matching -- and how the operator uses it, plus
the chess-run fixes (a longer control list; a scroll that moves nothing counts as nothing).

The checks need the real Pillow, which tests/conftest.py stands in for, so pytest runs this file as a plain
script in a fresh Python (test_the_locator_in_a_clean_python below); run_checks.py does the same on the
Windows CI, where OpenCV is installed, so the template matching is checked on a real OpenCV there."""
import io
import os
import subprocess
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run_in_a_clean_python():
    """(ok, output) of this file run as a script."""
    p = subprocess.run([sys.executable, os.path.abspath(__file__)], cwd=ROOT, capture_output=True, text=True,
                       timeout=180)
    return p.returncode == 0, (p.stdout + p.stderr)[-3000:]


def test_the_locator_in_a_clean_python():
    ok, out = run_in_a_clean_python()
    assert ok, out
    assert "FAIL" not in out and " ok " in out


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    from PIL import Image, ImageDraw  # noqa: E402
    from core import locate  # noqa: E402
    from core import operator as op  # noqa: E402


class Skip(Exception):
    pass


def _skip(why):
    raise Skip(why)


def _fake_screen_text(hits):
    """A stand-in for screen_text (Windows OCR): find_text returns the box of the first known phrase."""
    mod = types.ModuleType("screen_text")
    seen = []

    def find_text(description, img, origin=(0, 0), words=None, exclude=(), key=None):
        seen.append((description, img.size, tuple(origin)))
        box = hits.get(description.lower())
        if not box:
            return None
        l, t, r, b = box
        return {"found": description, "x1": l + origin[0], "y1": t + origin[1], "x2": r + origin[0],
                "y2": b + origin[1], "center_x": (l + r) // 2 + origin[0], "center_y": (t + b) // 2 + origin[1],
                "score": 1.0, "rank": 1, "also_at": []}
    mod.find_text, mod.seen = find_text, seen
    return mod


class _swap:
    def __init__(self, name, mod):
        self.name, self.mod = name, mod

    def __enter__(self):
        self.old = sys.modules.get(self.name)
        sys.modules[self.name] = self.mod
        return self.mod

    def __exit__(self, *a):
        if self.old is None:
            sys.modules.pop(self.name, None)
        else:
            sys.modules[self.name] = self.old


# ---- the grid ---------------------------------------------------------------------------------------------
def check_grid_cells_are_labelled_and_sized_to_the_picture():
    g = locate.make_grid(1400, 840, cell=70)
    assert (g.cols, g.rows) == (20, 12)
    assert g.parse("d7") == (3, 6, None) and g.parse(" D 7-3 ") == (3, 6, 3) and g.parse("D7.5") == (3, 6, 5)
    assert g.parse("V1") is None and g.parse("A13") is None and g.parse("D7.0") is None and g.parse("7D") is None
    assert g.rect("A1") == (0, 0, 70, 70)
    assert g.rect("B2.1") == (70, 70, 70 + 70 / 3, 70 + 70 / 3)
    assert g.rect("B2.9") == (70 + 140 / 3, 70 + 140 / 3, 140, 140)
    big = locate.make_grid(5000, 3000, cell=70)
    assert big.cols == 26 and big.rows == 20                 # labels never run past Z or 20


def check_a_cell_is_turned_into_screen_pixels_through_the_origin_and_the_scale():
    # a 1920-wide screen at (100, 50) shown at 0.5: the cell's middle in the picture, back on the screen
    g = locate.Grid(960, 540, 12, 6, origin=(100, 50), scale=0.5)
    assert g.point("A1") == (100 + 40 / 0.5, 50 + 45 / 0.5)
    assert g.point("L6") == (100 + 920 / 0.5, 50 + 495 / 0.5)
    assert g.point("A1.5") == g.point("A1")                 # the middle ninth is the middle
    assert g.point("A1.1")[0] < g.point("A1.3")[0] and g.point("A1.1")[1] < g.point("A1.7")[1]
    assert locate.Grid.from_dict(g.as_dict()).point("C4.2") == g.point("C4.2")
    assert g.point("Z9") is None


def check_the_grid_is_drawn_lightly_and_keeps_the_size():
    img = Image.new("RGB", (420, 280), (255, 255, 255))
    g = locate.make_grid(420, 280, cell=70)
    out = locate.draw_grid(img, g)
    assert out.size == img.size and out.mode == "RGB"
    assert out.getpixel((70, 140)) != (255, 255, 255)        # a line
    assert out.getpixel((105, 175)) == (255, 255, 255)       # inside a cell, away from its label: untouched
    assert "columns A to F" in locate.grid_note(g) and "rows 1 to 4" in locate.grid_note(g)


# ---- names, words and pictures --------------------------------------------------------------------------
MARKS = [{"n": 1, "role": "button", "name": "Add to cart", "x": 10, "y": 10, "rect": [0, 0, 20, 20]},
         {"n": 2, "role": "button", "name": "Add Bananas to cart", "x": 50, "y": 10, "rect": [40, 0, 60, 20]},
         {"n": 3, "role": "button", "name": "Checkout", "x": 90, "y": 10, "rect": [80, 0, 100, 20]},
         {"n": 4, "role": "link", "name": "Help centre", "x": 130, "y": 10, "rect": [120, 0, 140, 20]},
         {"n": 5, "role": "link", "name": "Help desk", "x": 170, "y": 10, "rect": [160, 0, 180, 20]}]


def check_a_control_is_found_by_its_name_only_when_one_fits():
    assert locate.find_control("add to cart", MARKS)["n"] == 1        # exact beats "contains"
    assert locate.find_control("checkout", MARKS)["n"] == 3
    assert locate.find_control("bananas", MARKS)["n"] == 2
    assert locate.find_control("help", MARKS) is None                 # two fit equally: not a guess
    assert locate.find_control("help desk", MARKS)["n"] == 5
    assert locate.find_control("", MARKS) is None and locate.find_control("pay", MARKS) is None


def check_words_are_found_by_local_ocr_on_the_plain_screenshot():
    img = Image.new("RGB", (300, 200))
    with _swap("screen_text", _fake_screen_text({"sign in": (100, 40, 160, 60)})) as st:
        assert locate.find_text("Sign in", img, origin=(1000, 500)) == (1130, 550)
        assert locate.find_text("Register", img) is None
        assert st.seen[0] == ("Sign in", (300, 200), (1000, 500))


def _board():
    """A picture with two copies of a small pattern and one different one."""
    rng = __import__("random").Random(7)
    img = Image.new("RGB", (400, 300), (240, 240, 240))
    d = ImageDraw.Draw(img)
    for _ in range(300):                                     # texture, so a match is unambiguous
        x, y = rng.randrange(400), rng.randrange(300)
        d.point((x, y), fill=(rng.randrange(200), rng.randrange(200), rng.randrange(200)))
    piece = Image.new("RGB", (24, 24), (255, 255, 255))
    pd = ImageDraw.Draw(piece)
    pd.ellipse((3, 3, 20, 20), fill=(20, 20, 20))
    pd.rectangle((9, 0, 14, 23), fill=(200, 30, 30))
    img.paste(piece, (50, 60))
    img.paste(piece, (300, 200))
    other = Image.new("RGB", (24, 24), (255, 255, 255))
    ImageDraw.Draw(other).rectangle((2, 2, 21, 21), outline=(0, 0, 255), width=3)
    img.paste(other, (180, 120))
    return img, piece


def check_a_known_picture_is_found_by_template_matching():
    try:
        import cv2  # noqa: F401
    except ImportError:
        _skip("OpenCV is not installed here (the Windows CI has it)")
    img, piece = _board()
    hits = locate.find_image(piece, img, origin=(10, 20))
    assert [(x, y) for x, y, _ in hits] == [(50 + 12 + 10, 60 + 12 + 20), (300 + 12 + 10, 200 + 12 + 20)] or \
        [(x, y) for x, y, _ in hits] == [(300 + 12 + 10, 200 + 12 + 20), (50 + 12 + 10, 60 + 12 + 20)]
    assert all(s >= 0.85 for _, _, s in hits)
    assert locate.find_image(Image.new("RGB", (500, 500)), img) == []          # bigger than the screen
    assert locate.find_image("no-such-picture", img) == []


def check_locate_dispatches_on_what_the_action_names():
    g = locate.Grid(700, 420, 10, 6, origin=(0, 0), scale=1.0)
    obs = {"grid": g.as_dict(), "marks": MARKS[:2], "all_marks": MARKS, "image": Image.new("RGB", (700, 420)),
           "image_origin": (5, 5)}
    assert locate.locate({"cell": "b2"}, obs) == ((105, 105), "grid cell B2")
    where, why = locate.locate({"cell": "Q2"}, obs)
    assert where is None and "not on the grid" in why
    assert locate.locate({"control": "help desk"}, obs)[0] == (170, 10)     # beyond the boxes drawn
    with _swap("screen_text", _fake_screen_text({"next": (10, 10, 30, 20)})):
        assert locate.locate({"find": "Next"}, obs)[0] == (25, 20)
        where, why = locate.locate({"find": "Back"}, obs)
        assert where is None and "not on the screen" in why
    assert locate.locate({"cell": "A1"}, {"marks": []}) == (None, "no grid was shown on this look")
    assert locate.locate({"action": "click"}, obs) == (None, "")


# ---- the operator uses it ---------------------------------------------------------------------------------
def _operator(capture=None):
    calls = []

    def dispatch(tool, args):
        calls.append((tool, dict(args)))
        return {"ok": True}
    from core.belief import Belief
    o = op.Operator(dispatch, lambda: None, lambda p, o_: "{}", sleep=lambda s: None, capture=capture,
                    belief=Belief(read_windows=lambda: {}, read_clipboard=lambda: None))
    o.belief.read_foreground = lambda: None          # a clean Python: never the real foreground window
    return o, calls


def check_the_operator_prefers_a_box_then_names_words_pictures_cells_and_a_point_last():
    o, calls = _operator()
    g = locate.Grid(700, 420, 10, 6)
    obs = {"marks": MARKS, "grid": g.as_dict(), "dims": (700, 420), "scale": 1.0, "origin": (0, 0)}
    assert o._target({"mark": 3, "cell": "A1", "point": [0, 0]}, obs)[0] == (90, 10)
    assert o._target({"cell": "A1", "point": [999, 999]}, obs)[0] == (35, 35)
    assert o._target({"point": [500, 500]}, obs)[0] == (350, 210)
    # a named target that is not there with a point beside it: the point is still used
    assert o._target({"cell": "Z1", "point": [500, 500]}, obs)[0] == (350, 210)
    # a named target that is not there and nothing else: the click is not made, and the model is told why
    what, r = __import__("core.executor", fromlist=["x"]).run_one(o.executor, {"action": "click", "cell": "Z1"}, obs, o._read_for)
    assert not r["ok"] and "not on the grid" in r["error"] and calls == []
    what, r = __import__("core.executor", fromlist=["x"]).run_one(o.executor, {"action": "click", "cell": "C3"}, obs, o._read_for)
    assert r["ok"] and calls == [("click_coords", {"x": 175, "y": 175, "reason_no_element": "operator: grid cell C3"})]


def check_find_on_the_text_route_takes_a_local_screenshot_not_a_model_call():
    shots = []

    def capture():
        shots.append(1)
        return Image.new("RGB", (800, 600)), (0, 0)
    o, calls = _operator(capture)
    obs = {"marks": [], "text_only": True, "window": 7, "rect": (0, 0, 800, 600)}
    with _swap("screen_text", _fake_screen_text({"accept offer": (400, 300, 480, 320)})):
        what, r = __import__("core.executor", fromlist=["x"]).run_one(o.executor, {"action": "click", "find": "Accept offer"}, obs, o._read_for)
    assert r["ok"] and shots == [1]
    assert calls[0][0] == "click_coords" and (calls[0][1]["x"], calls[0][1]["y"]) == (440, 310)


def check_the_text_route_keeps_find_and_drops_grid_cells_and_points():
    raw = ('{"see": "x", "actions": [{"action": "click", "find": "Next", "cell": "B2", "point": [1, 2]}, '
           '{"action": "click", "mark": 3}]}')
    env, acts = op.parse_actions(raw)
    assert acts[0]["find"] == "Next" and "cell" not in acts[0] and "point" not in acts[0]


def check_the_prompts_offer_the_locators():
    g = locate.Grid(700, 420, 10, 6)
    p = op.prompt("play chess", [], {"marks": MARKS, "dims": (700, 420), "grid": g.as_dict()})
    assert '"cell"' in p and '"find"' in p and "columns A to J" in p
    assert "columns A to" not in op.prompt("play chess", [], {"marks": MARKS, "dims": (700, 420)})
    t = op.text_prompt("buy milk", [], {"marks": MARKS})
    assert '"find"' in t and '"cell"' not in t


# ---- the chess-run fixes ------------------------------------------------------------------------------------
def check_a_whole_chess_board_fits_in_the_control_list():
    els = [{"role": "button", "name": f"{f}{r}", "rect": [x * 60, y * 60, x * 60 + 58, y * 60 + 58]}
           for y, r in enumerate(range(8, 0, -1)) for x, f in enumerate("abcdefgh")]
    els += [{"role": "button", "name": f"menu {i}", "rect": [600, i * 12, 700, i * 12 + 10]} for i in range(30)]
    marks = op.marks_from_elements(els, screen=(1920, 1080), limit=op.MAX_MARKS_TEXT)
    names = {m["name"] for m in marks}
    assert {"a1", "h1", "a2", "e2"} <= names                 # ranks 1 and 2 are no longer cut off
    listed = op.text_marks(marks)
    assert "'a1'" in listed and "'h1'" in listed
    assert op.MAX_MARKS >= 90 and op.MAX_MARKS_TEXT >= 150


def check_a_scroll_that_moves_nothing_counts_as_nothing():
    before = {"fp": "a", "window": 1, "marks": [], "texts": []}
    assert op.local_check({"action": "scroll"}, before, dict(before))[0] == "unchanged"
    assert op.local_check({"action": "scroll"}, before, {**before, "fp": "b"})[0] == "changed"
    assert op.local_check({"action": "type", "text": "x"}, before, dict(before))[0] == "unknown"


def check_a_repeated_action_at_different_cells_is_not_the_same_action():
    a, b = {"action": "click", "cell": "A1"}, {"action": "click", "cell": "B1"}
    assert op._where_named(a) != op._where_named(b)
    assert op._where_named({"action": "click", "mark": 3}) == ""


def check_the_browser_bench_shows_the_grid_and_keeps_the_plain_picture():
    from core import web_view

    class Page:
        def evaluate(self, js):
            return {"title": "Lab chess", "url": "http://127.0.0.1/chess.html", "width": 700, "height": 420,
                    "elements": [{"role": "button", "name": f"sq{i}", "rect": [i * 4, 300, i * 4 + 3 + 4, 310],
                                  "enabled": True} for i in range(0)] +
                                [{"role": "button", "name": "New game", "rect": [10, 10, 90, 30], "enabled": True}],
                    "texts": []}

        def screenshot(self, **k):
            buf = io.BytesIO()
            Image.new("RGB", (700, 420), (255, 255, 255)).save(buf, format="PNG")
            return buf.getvalue()

    view = web_view.WebView(Page())
    obs = view.observe()
    assert obs["grid"] and obs["grid"]["cols"] == 10 and obs["image"].size == (700, 420)
    assert obs["image"].getpixel((70, 200)) == (255, 255, 255)          # the plain picture has no grid on it
    img, origin = view.capture()
    assert img.size == (700, 420) and origin == (0, 0)


if __name__ == "__main__":
    bad = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("check_") and callable(fn):
            try:
                fn()
                print(f"  ok    {name}")
            except Skip as e:
                print(f"  skip  {name}: {e}")
            except Exception as e:
                bad += 1
                print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    sys.exit(1 if bad else 0)
