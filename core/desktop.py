"""The desktop model: every top-level window, read once per step, and the window actions Eva can take on any of
them.

Every step record's reading (core/belief.py) carries a Desktop: each window's program, title, whether it is in
front, minimised or maximised, where it is, and whether Eva opened it in this job. The planner sees it as a short
numbered list (W1, W2 ... stable for the whole job), so it knows what is already open before it opens anything,
and it can act on windows themselves: bring to front, send to back, minimise, maximise, restore, move, resize.
Each window action predicts its own result, and the result check (core/verify.py) reads it back from the next
Desktop.

General rules, no names of programs, windows or games:
  * an app that is already open is brought forward, not started again, unless a new one is asked for;
  * input goes only to the window in front, and only to the window that was read (core/executor.py);
  * a window action is checked against the desktop afterwards like any other step.
"""
from __future__ import annotations

import dataclasses
import os
import re
from typing import Optional

# window action -> (tool, the state the desktop must show afterwards)
WINDOW_OPS = {
    "front": ("focus_window", "front"),
    "back": ("send_window_to_back", "not_front"),
    "minimize": ("minimize_window", "minimized"),
    "maximize": ("maximize_window", "maximized"),
    "restore": ("restore_window", "restored"),
    "move": ("move_window", "moved"),
    "resize": ("resize_window", "resized"),
}
TOLERANCE = 16                                   # pixels: a window manager snaps and adds borders


@dataclasses.dataclass(frozen=True)
class Window:
    handle: int
    title: str
    app: str = ""                                 # the program behind it, as Windows names its process
    front: bool = False
    minimized: bool = False
    maximized: bool = False
    rect: Optional[tuple] = None                  # left, top, right, bottom
    z: int = 0                                    # 0 = top of the stack


@dataclasses.dataclass(frozen=True)
class Desktop:
    windows: tuple = ()                           # Window, front to back

    @property
    def front(self) -> Optional[Window]:
        return next((w for w in self.windows if w.front), None)

    def get(self, handle) -> Optional[Window]:
        try:
            handle = int(handle)
        except (TypeError, ValueError):
            return None
        return next((w for w in self.windows if w.handle == handle), None)

    @property
    def titles(self) -> dict:
        return {w.handle: w.title for w in self.windows}


def from_listing(listing) -> Desktop:
    """A Desktop from desktop_windows() (or from a plain list of {handle, title} for a simpler reader)."""
    rows = listing.get("windows") if isinstance(listing, dict) else listing
    out = []
    for i, w in enumerate(rows or []):
        try:
            out.append(Window(handle=int(w["handle"]), title=str(w.get("title") or ""), app=str(w.get("app") or ""),
                              front=bool(w.get("front")), minimized=bool(w.get("minimized")),
                              maximized=bool(w.get("maximized")),
                              rect=tuple(w["rect"]) if w.get("rect") else None, z=int(w.get("z", i))))
        except (KeyError, TypeError, ValueError):
            continue
    return Desktop(tuple(sorted(out, key=lambda w: w.z)))


def _words(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(s or "").lower()))


def find_app(desk: Desktop, name: str) -> Optional[Window]:
    """A window already open for the program the person named: the name as whole words in the window's program
    or its title. A store app's process is a shared host, so the title counts too. Front-most first."""
    want = _words(os.path.splitext(os.path.basename(str(name or "").strip().strip('"')))[0])
    if len(want) < 3:
        return None
    pat = re.compile(r"(?<![a-z0-9])" + re.escape(want) + r"(?![a-z0-9])")
    for w in desk.windows:
        if pat.search(_words(w.app)) or pat.search(_words(w.title)):
            return w
    return None


def state_holds(w: Optional[Window], state: str, args: dict) -> bool:
    """Whether the desktop shows the result a window action predicted."""
    if w is None:
        return False
    if state == "front":
        return w.front
    if state == "not_front":
        return not w.front
    if state == "minimized":
        return w.minimized
    if state == "maximized":
        return w.maximized
    if state == "restored":
        return not (w.minimized or w.maximized)
    if w.rect is None:
        return False
    left, top, right, bottom = w.rect
    if state == "moved":
        return abs(left - int(args.get("x", left))) <= TOLERANCE and abs(top - int(args.get("y", top))) <= TOLERANCE
    if state == "resized":
        return (abs((right - left) - int(args.get("w", right - left))) <= TOLERANCE
                and abs((bottom - top) - int(args.get("h", bottom - top))) <= TOLERANCE)
    return False


class Names:
    """W1, W2 ... for the windows of one job: a window keeps its number while it exists."""

    def __init__(self):
        self._n: dict[int, int] = {}

    def of(self, handle: int) -> str:
        if handle not in self._n:
            self._n[handle] = len(self._n) + 1
        return f"W{self._n[handle]}"

    def handle(self, ref) -> Optional[int]:
        m = re.fullmatch(r"\s*[Ww]?(\d+)\s*", str(ref or ""))
        if not m:
            return None
        k = int(m.group(1))
        return next((h for h, n in self._n.items() if n == k), None)


def describe(desk: Desktop, names: Names, opened_by_eva: set, limit: int = 12) -> list[str]:
    """The desktop for the planner, front to back, one line per window."""
    lines = []
    for w in desk.windows[:limit]:
        flags = [f for f, on in (("IN FRONT", w.front), ("minimised", w.minimized), ("maximised", w.maximized),
                                 ("opened by you", w.handle in opened_by_eva)) if on]
        app = f" ({w.app})" if w.app and _words(w.app) not in _words(w.title) else ""
        lines.append(f"{names.of(w.handle)} '{w.title[:50]}'{app}" + (f" [{', '.join(flags)}]" if flags else ""))
    if len(desk.windows) > limit:
        lines.append(f"... and {len(desk.windows) - limit} more behind")
    return lines
