"""Where on the screen? Worked out on the PC, without a model (2026-12-15, Adi on a call: "let AI call a tool
which will take screenshot of the screen, put the grid lines on it, return back the coordinates of the
particular area the LLM needs or Eva needs").

The model only says WHAT to press; these find WHERE, locally and exactly:
  - a numbered control      Windows UI Automation (the marks), exact rectangles          -> mark
  - words on the screen     local OCR (screen_text: Windows OCR), the words' own box     -> find
  - a known picture         OpenCV template matching (an icon, a logo)            -> find_image
  - anywhere else           a labelled grid drawn on the screenshot in code              -> cell ("D7", "D7.3")
General vision models are poor at giving exact pixel positions (the canvas runs of 2026-12-15);
naming a box, some words or a grid cell is something they do well, and the rest is arithmetic.
"""
import os
import re

COLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_CELL = re.compile(r"^\s*([A-Za-z])\s*(\d{1,2})(?:\s*[.\-/ ]\s*([1-9]))?\s*$")


class Grid:
    """A labelled grid over an image of w x h pixels (as the model sees it). Columns are letters left to right,
    rows numbers top to bottom; a cell can be narrowed to one of 9 parts, numbered like a phone keypad
    (1 top-left, 5 middle, 9 bottom-right): "D7.3" is the top-right ninth of D7."""

    def __init__(self, w, h, cols, rows, origin=(0, 0), scale=1.0):
        self.w, self.h, self.cols, self.rows = int(w), int(h), int(cols), int(rows)
        self.origin, self.scale = tuple(origin), float(scale or 1.0)

    def as_dict(self):
        return {"w": self.w, "h": self.h, "cols": self.cols, "rows": self.rows, "origin": list(self.origin),
                "scale": self.scale}

    @classmethod
    def from_dict(cls, d):
        return cls(d["w"], d["h"], d["cols"], d["rows"], tuple(d.get("origin") or (0, 0)), d.get("scale") or 1.0)

    def parse(self, label):
        """"D7" / "d7.3" / "D 7-3" -> (col index, row index, part or None); None when not on this grid."""
        m = _CELL.match(str(label or ""))
        if not m:
            return None
        c, r = COLS.index(m.group(1).upper()), int(m.group(2)) - 1
        if not (0 <= c < self.cols and 0 <= r < self.rows):
            return None
        return c, r, int(m.group(3)) if m.group(3) else None

    def rect(self, label):
        """The cell (or its part) in IMAGE pixels: (l, t, r, b), or None."""
        p = self.parse(label)
        if not p:
            return None
        c, r, part = p
        cw, ch = self.w / self.cols, self.h / self.rows
        l, t = c * cw, r * ch
        if part:
            pr, pc = divmod(part - 1, 3)
            l, t, cw, ch = l + pc * cw / 3, t + pr * ch / 3, cw / 3, ch / 3
        return l, t, l + cw, t + ch

    def point(self, label):
        """The middle of the cell (or its part) in SCREEN pixels, or None."""
        box = self.rect(label)
        if not box:
            return None
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return int(round(self.origin[0] + x / self.scale)), int(round(self.origin[1] + y / self.scale))


def make_grid(w, h, origin=(0, 0), scale=1.0, cell=None):
    """About 70 px cells (big enough to read their label, small enough to land on one control), at most
    26 columns and 20 rows."""
    import config
    cell = int(cell or getattr(config, "OPERATOR_GRID_CELL", 70) or 70)
    cols = max(2, min(26, round(w / cell)))
    rows = max(2, min(20, round(h / cell)))
    return Grid(w, h, cols, rows, origin, scale)


def draw_grid(img, grid):
    """A copy with thin grid lines and each cell's label in its top-left corner, light enough that the
    screen and the numbered boxes stay readable."""
    from PIL import Image, ImageDraw
    base = img.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cw, ch = grid.w / grid.cols, grid.h / grid.rows
    for c in range(1, grid.cols):
        x = round(c * cw)
        d.line([(x, 0), (x, grid.h)], fill=(0, 160, 255, 110), width=1)
    for r in range(1, grid.rows):
        y = round(r * ch)
        d.line([(0, y), (grid.w, y)], fill=(0, 160, 255, 110), width=1)
    for c in range(grid.cols):
        for r in range(grid.rows):
            label = f"{COLS[c]}{r + 1}"
            x, y = round(c * cw) + 2, round(r * ch) + 2
            d.rectangle((x - 1, y - 1, x + 7 * len(label) + 2, y + 11), fill=(255, 255, 255, 150))
            d.text((x, y - 1), label, fill=(0, 90, 200, 230))
    return Image.alpha_composite(base, layer).convert("RGB")


def grid_note(grid):
    return (f"A blue grid is drawn over the screenshot: columns A to {COLS[grid.cols - 1]} (left to right), rows 1 "
            f"to {grid.rows} (top to bottom); each cell's label is in its top-left corner. To press something that "
            "has no numbered box and no readable words, give \"cell\": \"D7\" -- or one ninth of it, numbered like a "
            "phone keypad (1 top-left, 5 middle, 9 bottom-right): \"D7.3\".")


# ---- the other locators ----------------------------------------------------------------------------------
def find_text(text, img, origin=(0, 0), exclude=()):
    """Words on the screen -> their middle in SCREEN pixels, by local OCR, or None. img is the plain
    screenshot (no boxes or grid drawn), at screen scale, whose top-left is `origin`."""
    import screen_text
    hit = screen_text.find_text(str(text or ""), img, origin=origin, exclude=exclude)
    if not hit:
        return None
    return int(hit["center_x"]), int(hit["center_y"])


def find_control(name, marks, role=None):
    """A control by its name in the UI Automation list: the exact name first, then one that starts with it,
    then one that contains it; None when no control or more than one equally good one fits."""
    want = " ".join(str(name or "").lower().split())
    if not want:
        return None
    pool = [m for m in marks or [] if not role or m.get("role") == role]
    for test in (lambda n: n == want, lambda n: n.startswith(want), lambda n: want in n):
        hits = [m for m in pool if test(" ".join(str(m.get("name") or "").lower().split()))]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None
    return None


def template_dir():
    import config
    return getattr(config, "OPERATOR_TEMPLATES", "") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "templates")


def find_image(template, img, origin=(0, 0), threshold=0.85, limit=8):
    """Where a known picture shows on the screen, by OpenCV template matching: [(x, y, score)] in SCREEN
    pixels, best first, overlapping hits once. template: a PIL image, a path, or a name in the templates
    folder (assets/templates/<name>.png). [] when OpenCV is not installed or nothing matches."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    from PIL import Image
    if isinstance(template, str):
        path = template if os.path.isfile(template) else os.path.join(template_dir(), template + ".png")
        if not os.path.isfile(path):
            return []
        template = Image.open(path)
    hay = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    nee = cv2.cvtColor(np.array(template.convert("RGB")), cv2.COLOR_RGB2GRAY)
    th, tw = nee.shape[:2]
    if th > hay.shape[0] or tw > hay.shape[1]:
        return []
    res = cv2.matchTemplate(hay, nee, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= threshold)
    cands = sorted(((float(res[y, x]), int(x), int(y)) for y, x in zip(ys, xs)), reverse=True)
    out = []
    for score, x, y in cands:
        cx, cy = x + tw // 2 + origin[0], y + th // 2 + origin[1]
        if all(abs(cx - ox) > tw // 2 or abs(cy - oy) > th // 2 for ox, oy, _ in out):
            out.append((cx, cy, round(score, 3)))
        if len(out) >= limit:
            break
    return out


# ---- Windows display scaling ---------------------------------------------------------------------------
def dpi_factor(shot_w, shot_h, click_size=None):
    """Click pixels per screenshot pixel. 1.0 in a DPI-aware process (Eva: structure.py). In one that is not,
    Windows gives the mouse a smaller, scaled desktop than the capture: 1920 captured, 1536 to click at
    125 %. click_size: (w, h) of the virtual desktop as the mouse sees it (None = ask Windows)."""
    if click_size is None:
        try:
            import ctypes
            u = ctypes.windll.user32
            click_size = (u.GetSystemMetrics(78), u.GetSystemMetrics(79))    # SM_CX/CYVIRTUALSCREEN
        except Exception:
            return 1.0
    cw, ch = click_size
    if not (cw and ch and shot_w and shot_h):
        return 1.0
    f = cw / float(shot_w)
    if abs(f - ch / float(shot_h)) > 0.02 or abs(f - 1.0) < 0.01:
        return 1.0                       # not a uniform scale (a crop, a part of the desktop): leave it
    return f


def locate(act, obs, capture=None):
    """The screen point for an action that names its target without a numbered box:
    "cell" (the grid), "find" (words, by OCR), "find_image" (a known picture), "control" (a name in the
    control list). Returns ((x, y), label) or (None, why). capture() -> (plain screenshot, origin) is called
    only when words or a picture must be looked for and the look has no plain screenshot."""
    if act.get("cell"):
        g = obs.get("grid")
        if not g:
            return None, "no grid was shown on this look"
        grid = Grid.from_dict(g)
        pt = grid.point(act["cell"])
        if pt is None:
            return None, f"cell {act['cell']!r} is not on the grid (A1 to {COLS[grid.cols - 1]}{grid.rows})"
        return pt, f"grid cell {str(act['cell']).upper()}"
    if act.get("control"):
        m = find_control(act["control"], obs.get("all_marks") or obs.get("marks"))
        if m:
            return (m["x"], m["y"]), f"[{m.get('n')}] {m['role']} '{m['name']}'"
        return None, f"no single control named {act['control']!r} is listed"
    if act.get("find") or act.get("find_image"):
        img, origin = obs.get("image"), tuple(obs.get("image_origin") or (0, 0))
        if img is None and capture:
            try:
                img, origin = capture()
            except Exception:
                img = None
        if img is None:
            return None, "could not take a screenshot to look for it"
        if act.get("find"):
            pt = find_text(act["find"], img, origin)
            return (pt, f"the words '{str(act['find'])[:40]}'") if pt else \
                (None, f"the words {str(act['find'])[:40]!r} are not on the screen (OCR)")
        hits = find_image(act["find_image"], img, origin)
        if not hits:
            return None, f"the picture {act['find_image']!r} is not on the screen"
        try:
            k = max(1, int(act.get("nth") or 1)) - 1
        except (TypeError, ValueError):
            k = 0
        if k >= len(hits):
            return None, f"the picture {act['find_image']!r} shows {len(hits)} time(s), not {k + 1}"
        x, y, s = hits[k]
        return (x, y), f"the picture '{act['find_image']}' ({s:.2f})"
    return None, ""


# ---- the screen_map tool: everything above, as one list, no model --------------------------------------------
def screen_map(query="", cell="", grid=True, img=None, origin=(0, 0), window=None):
    """Named targets on screen with click coordinates, found locally: the window's controls (UI Automation),
    words (OCR), known pictures (template matching). query: keep the best matches for these words. cell: a
    cell of the labelled grid -> its click point. Returns {"ok", "targets", "grid", "image" (path of the
    labelled screenshot), "dpi"}."""
    import tempfile
    if img is None:
        import vision
        img, origin = vision._capture()
        if img is None:
            return {"ok": False, "error": "could not capture the screen"}
    f = dpi_factor(img.width, img.height)
    g = make_grid(img.width, img.height, origin=origin)
    if cell:
        pt = g.point(cell)
        if pt is None:
            return {"ok": False, "error": f"'{cell}' is not on the grid (A1 to {COLS[g.cols - 1]}{g.rows})"}
        return {"ok": True, "cell": str(cell).upper(), "x": int(pt[0] * f), "y": int(pt[1] * f)}
    targets = []
    try:                                                    # 1. the window's own controls
        import desktop_control as dc
        import structure
        from core import operator as op
        h = window if window is not None else (dc.get_foreground_app() or {}).get("handle")
        if h and h > 0 and not dc.is_own_window(int(h)):
            for m in op.marks_from_elements(structure.snapshot(int(h)), screen=(origin[0] + img.width,
                                                                                 origin[1] + img.height),
                                            limit=op.MAX_MARKS_TEXT):
                targets.append({"kind": "control", "name": f"{m['role']} '{m['name']}'",
                                "x": int(m["x"] * f), "y": int(m["y"] * f)})
    except Exception:
        pass
    try:                                                    # 2. words drawn on the screen
        import screen_text
        from core import operator as op
        for m in op.marks_from_words(screen_text.ocr_words(img) or [], origin):
            targets.append({"kind": "text", "name": m["name"], "x": int(m["x"] * f), "y": int(m["y"] * f)})
    except Exception:
        pass
    labelled = img
    try:                                                    # 3. known pictures
        for fn in sorted(os.listdir(template_dir())):
            if fn.lower().endswith(".png"):
                for x, y, s in find_image(fn[:-4], img, origin):
                    targets.append({"kind": "image", "name": fn[:-4], "x": int(x * f), "y": int(y * f), "score": s})
    except OSError:
        pass
    if query:
        import screen_text
        q = re.findall(r"[a-z0-9]+", str(query).lower())

        def score(name):
            n = re.findall(r"[a-z0-9]+", str(name).lower())
            return sum(max(screen_text.word_score(a, b) for b in n) for a in q) / len(q) if q and n else 0.0
        ranked = sorted(((round(score(t["name"]), 3), t) for t in targets), key=lambda p: -p[0])
        targets = [dict(t, match=s) for s, t in ranked if s >= 0.6][:10]
    path = None
    if grid:
        try:
            path = os.path.join(tempfile.gettempdir(), "eva-screen-map.png")
            draw_grid(labelled, make_grid(labelled.width, labelled.height)).save(path)
        except Exception:
            path = None
    return {"ok": True, "targets": targets[:300], "count": len(targets), "grid": g.as_dict(), "image": path,
            "dpi": round(f, 3),
            "how": "click a target's x,y with click_coords; or name a grid cell (cell='D7') of the labelled image"}


def remember_image(name, rect):
    """Save the screen area rect (screen pixels) as a known picture in the templates folder."""
    import vision
    img, _ = vision._capture(tuple(rect))
    if img is None:
        return {"ok": False, "error": "could not capture that area"}
    folder = template_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, re.sub(r"[^\w\-]", "_", str(name)) + ".png")
    img.save(path)
    return {"ok": True, "path": path, "use": f"find_image: '{os.path.basename(path)[:-4]}'"}
