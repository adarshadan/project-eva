"""Pillars 1 and 2 of the step record (core/step_record.py): what Eva knows about the PC, read by code.

A Reading is the state just before or after one action: the window in front, its controls and their values,
the top-level windows, and a fingerprint of the clipboard (a hash only: its text is never kept or logged).
diff() says exactly what changed between two readings. Generic: windows, controls, values, the clipboard.
"""
from __future__ import annotations

import dataclasses
import hashlib
import logging
import time
from typing import Callable, Optional

log = logging.getLogger(__name__)

INPUT_ROLES = ("field", "combo box", "document", "spinner", "edit", "text field", "search box")


def control_key(mark: dict) -> str:
    return f"{str(mark.get('role') or '').lower()}|{str(mark.get('name') or '').strip()}"


def _value(mark: dict) -> Optional[str]:
    st = str(mark.get("state") or "")
    return st.split("value: ", 1)[1] if "value: " in st else None


@dataclasses.dataclass(frozen=True)
class Reading:
    seq: int                                  # actions executed in this job when it was read
    at: float                                 # time.monotonic() of the reading
    window: Optional[int]
    title: str
    fp: str
    values: dict                              # control key -> its text (inputs only, as structure.py read them)
    controls: frozenset                       # control keys present
    texts: tuple
    windows: dict                             # top-level window handle -> title
    clipboard: Optional[str]                  # sha256 prefix of the clipboard text, or None if unreadable
    obs: dict = dataclasses.field(compare=False, repr=False, default_factory=dict)


def clipboard_fingerprint(text: Optional[str]) -> Optional[str]:
    return None if text is None else hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _read_clipboard() -> Optional[str]:
    try:
        import pyperclip
        return clipboard_fingerprint(pyperclip.paste() or "")
    except Exception:
        return None


def _read_windows() -> dict:
    try:
        import desktop_control as dc
        return {int(w["handle"]): str(w.get("title") or "") for w in dc.list_windows().get("windows") or []}
    except Exception:
        return {}


class Belief:
    """The job's state as code reads it. seq counts the actions the executor has run."""

    def __init__(self, read_windows: Optional[Callable[[], dict]] = None,
                 read_clipboard: Optional[Callable[[], Optional[str]]] = None):
        # looked up when called, so tests can replace the module's readers
        self.read_windows = read_windows or (lambda: _read_windows())
        self.read_clipboard = read_clipboard or (lambda: _read_clipboard())
        self.seq = 0
        self.start: Optional[Reading] = None           # the inventory when the job began
        self.last: Optional[Reading] = None
        self.clipboard_set_by_eva: Optional[str] = None
        self.verified: dict[str, str] = {}             # control key -> a value Eva put there and verified
        self.typed: list[str] = []                     # every text Eva typed in this job

    def read(self, obs: Optional[dict]) -> Reading:
        obs = obs or {}
        marks = obs.get("marks") or []
        values = {}
        for m in marks:
            v = _value(m)
            if v is not None and str(m.get("role") or "").lower() in INPUT_ROLES:
                values.setdefault(control_key(m), v)
        r = Reading(seq=self.seq, at=time.monotonic(), window=obs.get("window"), title=str(obs.get("title") or ""),
                    fp=str(obs.get("fp") or ""), values=values, controls=frozenset(control_key(m) for m in marks),
                    texts=tuple(obs.get("texts") or ()), windows=self.read_windows(),
                    clipboard=self.read_clipboard(), obs=obs)
        if self.start is None:
            self.start = r
        self.last = r
        return r

    def fresh(self, reading: Optional[Reading]) -> bool:
        """Read after the last action: nothing has been done since."""
        return reading is not None and reading.seq == self.seq

    def summary(self, limit: int = 15) -> list[str]:
        """A short inventory for the model: what already exists, so nothing is opened twice."""
        r = self.last
        if r is None:
            return []
        lines = [f"window in front: '{r.title}'"]
        others = [t for h, t in r.windows.items() if h != r.window and t][:6]
        if others:
            lines.append("other windows already open: " + "; ".join(f"'{t[:50]}'" for t in others))
        for k, v in list(r.values.items())[:6]:
            lines.append(f"{k.split('|', 1)[1] or k} holds {v[:60]!r}")
        if self.verified:
            lines.append("done and verified (keep unchanged): " +
                         "; ".join(f"{k.split('|', 1)[1]}={v[:30]!r}" for k, v in list(self.verified.items())[:4]))
        lines.append("clipboard: " + ("set by me" if r.clipboard and r.clipboard == self.clipboard_set_by_eva
                                      else "NOT set by me -- never paste it"))
        return lines[:limit]


@dataclasses.dataclass
class Diff:
    window_changed: bool
    new_windows: dict
    closed_windows: dict
    values: dict                       # key -> (before or None, after or None)
    appeared: frozenset
    disappeared: frozenset
    new_texts: tuple
    clipboard_changed: bool

    @property
    def nothing(self) -> bool:
        return not (self.window_changed or self.new_windows or self.closed_windows or self.values or self.appeared
                    or self.disappeared or self.new_texts or self.clipboard_changed)


def diff(a: Reading, b: Reading) -> Diff:
    keys = set(a.values) | set(b.values)
    values = {k: (a.values.get(k), b.values.get(k)) for k in keys if a.values.get(k) != b.values.get(k)
              and (k in a.controls and k in b.controls)}        # a control that came or went is not a value change
    return Diff(window_changed=a.window != b.window,
                new_windows={h: t for h, t in b.windows.items() if h not in a.windows},
                closed_windows={h: t for h, t in a.windows.items() if h not in b.windows},
                values=values, appeared=b.controls - a.controls, disappeared=a.controls - b.controls,
                new_texts=tuple(t for t in b.texts if t not in set(a.texts)),
                clipboard_changed=(a.clipboard is not None and b.clipboard is not None and a.clipboard != b.clipboard))
