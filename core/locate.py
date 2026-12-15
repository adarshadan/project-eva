"""Where on the screen? Worked out on the PC, without a model (2026-12-15, Adi on a call: "let AI call a tool
which will take screenshot of the screen, put the grid lines on it, return back the coordinates of the
particular area the LLM needs or Eva needs").

The model only says WHAT to press; these find WHERE, locally and exactly:
  - a numbered control      Windows UI Automation (the marks), exact rectangles          -> mark
  - words on the screen     local OCR (screen_text: Windows OCR), the words' own box     -> find
  - a known picture         OpenCV template matching (a chess piece, an icon)            -> find_image
  - anywhere else           a labelled grid drawn on the screenshot in code              -> cell ("D7", "D7.3")
General vision models are poor at giving exact pixel positions (the chess and word-game runs, 2026-12-15);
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


# ---- a chess board, from its pixels ---------------------------------------------------------------------
# A board drawn on a canvas has no controls and no words; its squares are found from the pixels instead and
# named a1..h8 (white at the bottom), so the model says "square": "e2" and the click lands in the middle of
# e2. Checked on the scenario page 2026-12-15: found in 0.11 s, 56 px squares exactly, all 9 pieces placed.
FILES = "abcdefgh"


def _gray(img):
    import numpy as np
    return np.asarray(img.convert("L"), dtype=np.float32)


def _lines_profile(g, axis):
    """How much of each column (axis=0) or row (axis=1) is a strong edge."""
    import numpy as np
    d = np.abs(np.diff(g, axis=1)) if axis == 0 else np.abs(np.diff(g, axis=0))
    strong = (d > 18).astype(np.float32)
    p = strong.sum(axis=0) if axis == 0 else strong.sum(axis=1)
    return np.maximum.reduce([p, np.roll(p, 1), np.roll(p, -1)])        # +-1 px tolerance


def _best_runs(p, lmin, lmax, top=6):
    """(score, start, L): 7 equally spaced strong lines -- the inside lines of 8 equal cells."""
    import numpy as np
    out, n = [], len(p)
    for L in range(lmin, lmax + 1):
        span = 6 * L
        if span >= n - 2:
            break
        idx = np.arange(0, n - span - 1)
        s = np.stack([p[idx + k * L] for k in range(7)]).min(axis=0)
        s = np.where(s >= 6 * L * 0.55, s / (8.0 * L), 0)      # each inside line runs ~the whole board
        for i in np.argsort(s)[-2:]:
            if s[i] > 0:
                out.append((float(s[i]), int(idx[i]) - L, L))
    out.sort(reverse=True)
    return out[:top]


def _checker_score(g, x0, y0, L):
    """How clearly the 64 cells alternate light and dark, judged near each cell's corners (a piece stands
    in the middle). 0 = not a board."""
    import numpy as np
    h, w = g.shape
    if x0 < 0 or y0 < 0 or x0 + 8 * L > w or y0 + 8 * L > h:
        return 0.0
    q = max(2, L // 6)
    vals = np.zeros((8, 8), np.float32)
    for r in range(8):
        for c in range(8):
            x, y = x0 + c * L, y0 + r * L
            patches = [g[y + 1:y + 1 + q, x + 1:x + 1 + q], g[y + 1:y + 1 + q, x + L - 1 - q:x + L - 1],
                       g[y + L - 1 - q:y + L - 1, x + 1:x + 1 + q], g[y + L - 1 - q:y + L - 1, x + L - 1 - q:x + L - 1]]
            vals[r, c] = float(np.median(np.concatenate([p.ravel() for p in patches])))
    par = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(bool)
    a, b = vals[~par], vals[par]
    gap = abs(float(np.median(a)) - float(np.median(b)))
    if gap < 12:
        return 0.0
    mid = (np.median(a) + np.median(b)) / 2
    agree = ((vals > mid) == (~par if np.median(a) > np.median(b) else par)).sum()
    # 61 of 64: a board found one square off still has 56 cells that alternate -- it must not pass
    return float(agree) / 64.0 * min(1.0, gap / 40.0) if agree >= 61 else 0.0


def _refine(g, x0, y0, L, reach=3):
    """x0, y0 and L each moved up to `reach` px to where the inside lines are strongest (full resolution)."""
    import numpy as np
    px, py = _lines_profile(g, 0), _lines_profile(g, 1)

    def strength(p, start, side):
        return sum(p[i] for i in (int(round(start + k * side)) for k in range(1, 8)) if 0 <= i < len(p))
    best = (strength(px, x0, L) + strength(py, y0, L), x0, y0, L)
    for dl in np.arange(-1.0, 1.01, 0.25):
        side = L + dl
        for dx in range(-reach, reach + 1):
            sx = strength(px, x0 + dx, side)
            for dy in range(-reach, reach + 1):
                s = sx + strength(py, y0 + dy, side)
                if s > best[0]:
                    best = (s, x0 + dx, y0 + dy, side)
    return best[1], best[2], best[3]


def find_board(img, max_w=960):
    """(x0, y0, L) of an 8x8 checkerboard in IMAGE pixels (L = one square's side), or None."""
    import numpy as np
    s = min(1.0, max_w / float(img.width))
    small = img if s >= 1.0 else img.resize((int(img.width * s), int(img.height * s)))
    g = _gray(small)
    h, w = g.shape
    lmax = min(w, h) // 8
    xs, ys = _best_runs(_lines_profile(g, 0), 12, lmax), _best_runs(_lines_profile(g, 1), 12, lmax)
    best = None
    for _, x0, lx in xs:
        for _, y0, ly in ys:
            if abs(lx - ly) > 1:
                continue
            L = (lx + ly) / 2.0
            for dx in (-1, 0, 1):              # 7 equal lines fit lines 0-6, 1-7 or 2-8 of the board
                for dy in (-1, 0, 1):
                    cx, cy = int(round(x0 + dx * L)), int(round(y0 + dy * L))
                    sc = _checker_score(g, cx, cy, int(round(L)))
                    if sc > 0 and (best is None or sc > best[0]):
                        best = (sc, cx, cy, L)
    if not best:
        return None
    _, x0, y0, L = best
    x0, y0, L = x0 / s, y0 / s, L / s
    if s < 1.0:
        x0, y0, L = _refine(_gray(img), x0, y0, L, reach=int(np.ceil(1.5 / s)))
    return int(round(x0)), int(round(y0)), float(L)


def board_squares(board, white_bottom=True):
    """{"a1": (cx, cy), ...} in image pixels for a board (x0, y0, L)."""
    x0, y0, L = board
    out = {}
    for r in range(8):
        for c in range(8):
            f = FILES[c] if white_bottom else FILES[7 - c]
            out[f"{f}{8 - r if white_bottom else r + 1}"] = (x0 + (c + 0.5) * L, y0 + (r + 0.5) * L)
    return out


def occupancy(img, board, white_bottom=True):
    """{"e2": "piece" | "light piece" | "dark piece"} for the squares a piece stands on. A colour only when
    the pixels say so clearly: outline glyphs (the Unicode white pieces on the scenario page) let the
    square show through, so a white and a black pawn both cover ~21 % of a light square in dark (measured
    2026-12-15) -- that is "a piece", and which one is for templates or the eyes."""
    import numpy as np
    g = _gray(img)
    L = board[2]
    out = {}
    for name, (cx, cy) in board_squares(board, white_bottom).items():
        r = max(2, int(L * 0.3))
        mid = g[int(cy) - r:int(cy) + r, int(cx) - r:int(cx) + r]
        q, inset = max(2, int(L * 0.1)), max(2, int(L * 0.08))
        l, t, rr, bb = int(cx - L / 2), int(cy - L / 2), int(cx + L / 2), int(cy + L / 2)
        corners = [g[t + inset:t + inset + q, l + inset:l + inset + q], g[t + inset:t + inset + q, rr - inset - q:rr - inset],
                   g[bb - inset - q:bb - inset, l + inset:l + inset + q], g[bb - inset - q:bb - inset, rr - inset - q:rr - inset]]
        corner = np.concatenate([c.ravel() for c in corners if c.size]) if any(c.size for c in corners) else np.array([])
        if mid.size == 0 or corner.size == 0:
            continue
        bg = float(np.median(corner))
        lighter, darker = float((mid > bg + 25).mean()), float((mid < bg - 40).mean())
        if lighter + darker < 0.06:
            continue
        if lighter >= 0.12 and lighter >= 0.5 * darker:
            out[name] = "light piece"
        elif darker >= 0.35 and lighter < 0.04:
            out[name] = "dark piece"
        else:
            out[name] = "piece"
    return out


def draw_board(img, board, white_bottom=True):
    """A copy with each square's name in its corner."""
    from PIL import ImageDraw
    out = img.copy()
    d = ImageDraw.Draw(out)
    x0, y0, L = board
    d.rectangle((x0, y0, x0 + 8 * L, y0 + 8 * L), outline=(0, 200, 90), width=2)
    for name, (cx, cy) in board_squares(board, white_bottom).items():
        lx, ly = int(cx - L / 2) + 2, int(cy - L / 2) + 2
        d.rectangle((lx, ly, lx + 15, ly + 11), fill=(255, 255, 255))
        d.text((lx + 1, ly), name, fill=(0, 120, 40))
    return out


def board_note(obs):
    held = obs.get("pieces") or {}
    return ("A CHESS BOARD is on screen (found from its pixels, white at the bottom): each square's name (a1..h8) "
            "is in its corner. To press a square give \"square\": \"e2\" -- it lands in the middle of that square. "
            "To move a piece: its own square first, then the target square. Squares with a piece (colour only "
            "where certain): " + (", ".join(f"{k} {v}" for k, v in sorted(held.items())) or "none found") + ".")


def locate(act, obs, capture=None):
    """The screen point for an action that names its target without a numbered box:
    "square" (a board's square), "cell" (the grid), "find" (words, by OCR), "find_image" (a known picture),
    "control" (a name in the control list). Returns ((x, y), label) or (None, why). capture() -> (plain
    screenshot, origin) is called only when words or a picture must be looked for and the look has none."""
    if act.get("square"):
        sq = str(act["square"]).strip().lower()
        squares = obs.get("squares") or {}
        if sq in squares:
            return tuple(squares[sq]), f"square {sq}"
        return None, (f"{sq!r} is not a square of the board on screen" if squares
                      else "no board was found on this look")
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
    words (OCR), a board's squares, known pictures (template matching). query: keep the best matches for
    these words. cell: a cell of the labelled grid -> its click point. Returns {"ok", "targets", "grid",
    "image" (path of the labelled screenshot), "board", "dpi"}."""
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
    board_out, labelled = None, img
    try:                                                    # 3. a board, by its pixels
        board = find_board(img)
        if board:
            occ = occupancy(img, board)
            board_out = {"squares": {}, "square_size": round(board[2] * f, 1)}
            for name, (cx, cy) in board_squares(board).items():
                x, y = int((origin[0] + cx) * f), int((origin[1] + cy) * f)
                board_out["squares"][name] = {"x": x, "y": y, **({"piece": occ[name]} if name in occ else {})}
                targets.append({"kind": "square", "name": f"square {name}" + (f" ({occ[name]})" if name in occ else ""),
                                "x": x, "y": y})
            labelled = draw_board(img, board)
    except Exception:
        pass
    try:                                                    # 4. known pictures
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
            "board": board_out, "dpi": round(f, 3),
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
