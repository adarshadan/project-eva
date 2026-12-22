"""Pillar 3's prediction checked against what really happened (design review "Eva: think before acting").

The expected change uses a small fixed vocabulary, so code can test it:

    {"change": "value",        "target": <control number>, "equals": "<text>"}   a field/document holds exactly this
    {"change": "visible",      "text": "<words>"}                               these words are on screen
    {"change": "window_opens", "title": "<words, optional>"}                    a new window or dialog
    {"change": "window_closes"}                                                 the window in front goes away
    {"change": "state",        "target": <control number>, "state": "selected"} a control's state
    {"change": "none"}                                                          nothing should change
    {"change": "unknown"}                                                       exploratory: observe (limited)

Outcomes, worst first: harmful (content Eva did not write, verified work overwritten), surprise (an
unpredicted change), missed (the predicted change did not happen), match, observed (nothing was predicted).
Text checks are EXACT: a field must equal what was typed, a document its baseline plus what was typed --
"contains" let extra text through: a stray line before the expected text still passed.
Generic: windows, controls, values, the clipboard; no app names.
"""
from __future__ import annotations

import re
from typing import Optional

from core import desktop as desk
from core.belief import INPUT_ROLES, Belief, Diff, Reading, control_key, diff

KINDS = ("value", "visible", "window_opens", "window_closes", "state", "none", "unknown")
DERIVED = ("window", "app_in_front")          # added by code only, never taken from the model
LINE_ROLES = ("field", "combo box", "spinner", "edit", "text field", "search box")
VALUE_MAX = 150                       # structure.py reads values to 160 characters: past this, prefix only

# Text that looks like a command to a shell, appearing where Eva did not type it, is a harmful surprise.
COMMAND_LIKE = re.compile(
    r"^\s*(!\s*\S|(powershell|pwsh|cmd(\.exe)?)\s+[-/]|remove-item\b|rm\s+-r|del\s+/[a-z]|rmdir\s+/s|rd\s+/s|"
    r"format\s+[a-z]:|invoke-(expression|webrequest)\b|iex\s*\(|curl\s+\S+.*\|\s*(sh|bash)|reg\s+delete\b)", re.I)


def _norm(s: object) -> str:
    return " ".join(str(s or "").split())


def _mark(reading: Reading, n: object) -> Optional[dict]:
    try:
        n = int(str(n).strip().strip("[]"))
    except (TypeError, ValueError):
        return None
    return next((m for m in reading.obs.get("marks") or [] if m.get("n") == n), None)


def normalize(act: dict, now: Reading, model_expect: object) -> list[dict]:
    """The model's expectation in the fixed vocabulary, plus what code can derive itself (typing into a
    readable field must leave exactly that text). Anything unparseable becomes "unknown"."""
    items: list[dict] = []
    raw = model_expect if isinstance(model_expect, list) else ([model_expect] if model_expect else [])
    for e in raw:
        if isinstance(e, str) and e.strip():
            items.append({"change": "visible", "text": e.strip()[:120], "loose": True})   # words, not a prediction
        elif isinstance(e, dict) and e.get("change") in KINDS:
            item = {k: v for k, v in e.items() if k in ("change", "target", "equals", "text", "title", "state")}
            m = _mark(now, item.get("target")) if item["change"] == "value" else None
            if item["change"] == "value" and (m is None or str(m.get("role") or "").lower() not in INPUT_ROLES):
                # a value predicted for something that is not a readable field (a display, a label, no control):
                # what can be checked is whether those words show
                item = {"change": "visible", "text": str(item.get("equals") or "")[:120], "loose": True, "exact": True}
            items.append(item)
    kind = act.get("action")
    target = _mark(now, act.get("mark"))
    if kind == "type" and target and str(target.get("role") or "").lower() in INPUT_ROLES and not act.get("enter"):
        text = str(act.get("text") or "")
        key = control_key(target)
        before = now.values.get(key)
        role = str(target.get("role") or "").lower()
        if role in LINE_ROLES or act.get("replace"):
            want = text                                   # a one-line field: typing replaces (core/operator.py)
        elif before is not None and len(before) < VALUE_MAX:
            want = before + text                          # a document: its text so far, plus what was typed
        else:
            want = None
        if want is not None:
            items = [i for i in items if not (i["change"] == "value" and _mark(now, i.get("target")) is target)]
            items.append({"change": "value", "target": act.get("mark"), "equals": want, "derived": True})
    if kind == "open_url" and not any(i["change"] == "window_opens" for i in items):
        items.append({"change": "window_opens", "soft": True})   # a browser may add a tab instead
    if kind == "open_app":
        # opened or brought forward, it must END UP IN FRONT: a window that opens behind is no use to the job
        items = [i for i in items if i["change"] != "window_opens"]
        items.append({"change": "app_in_front", "app": str(act.get("app") or act.get("text") or "")})
    if kind == "window" and act.get("handle") and act.get("op") in desk.WINDOW_OPS:
        items = [{"change": "window", "handle": int(act["handle"]), "state": desk.WINDOW_OPS[act["op"]][1],
                  "args": {k: act[k] for k in ("x", "y", "w", "h") if k in act}}]
    return items or [{"change": "unknown"}]


def _shown_exactly(text: str, r: Reading) -> bool:
    """The whole text appears as written in one of the window's texts, control names or values."""
    want = _norm(text).lower()
    pool = [r.title] + list(r.texts) + [str(m.get("name") or "") for m in r.obs.get("marks") or []] + list(r.values.values())
    return bool(want) and any(want in _norm(p).lower() for p in pool)


def _seen(words: str, r: Reading) -> bool:
    """The words are on screen: the operator's own test (a short phrase as written, or most of a long one's
    words), so "Save As dialog" matches a dialog titled "Save as"."""
    from core.operator import expected_seen
    return expected_seen(words, r.obs)


def check(items: list[dict], act: dict, before: Reading, after: Reading, belief: Belief) -> tuple[str, str, Diff]:
    """(outcome, words, diff). The batch stops on anything but match or observed."""
    d = diff(before, after)
    typed_now = str(act.get("text") or "") if act.get("action") == "type" else ""
    mine = [t for t in belief.typed + [typed_now] if t]

    # harmful: command-like text Eva did not type, anywhere new
    fresh = list(d.new_texts) + [v[1] for v in d.values.values() if v[1]]
    for text in fresh:
        for line in str(text).splitlines() or [str(text)]:
            if COMMAND_LIKE.search(line) and not any(_norm(line) in _norm(t) or _norm(t) in _norm(line) for t in mine):
                return "harmful", f"text Eva did not write appeared: {line.strip()[:60]!r}", d
    # harmful: a value Eva verified earlier was changed by this step
    targets = {control_key(m) for m in (_mark(before, i.get("target")) for i in items if i.get("target") is not None) if m}
    for key, (old, new) in d.values.items():
        if key in belief.verified and key not in targets and new != belief.verified[key]:
            return "harmful", f"'{key.split('|', 1)[1]}' held verified work ({old!r}) and changed to {new!r}", d
    # The clipboard changing is no surprise: the person copies things while she works, and a click on "Copy" does it too.
    # It stopped the job and filled her thinking (2026-12-22 14:50). What matters is guarded where it matters: a paste of
    # anything she did not copy herself is refused before it happens (core/executor.py).
    # surprise: text Eva just typed landed in another field
    if typed_now:
        for key, (old, new) in d.values.items():
            if key not in targets and new and _norm(typed_now) in _norm(new) and _norm(typed_now) not in _norm(old):
                return "surprise", f"what I typed went into '{key.split('|', 1)[1]}', not the target", d
    kinds = {i["change"] for i in items}
    # surprise: a new window nobody predicted, when the prediction said exactly what would change
    if d.new_windows and kinds <= {"value", "state", "none"}:
        return "surprise", "a new window opened: " + "; ".join(f"'{t[:40]}'" for t in list(d.new_windows.values())[:2]), d
    if "none" in kinds and (d.values or d.window_changed or d.new_windows):
        return "surprise", "something changed where nothing should have", d

    loose_seen = any(i.get("loose") and (_shown_exactly(str(i.get("text") or ""), after) if i.get("exact")
                                         else _seen(str(i.get("text") or ""), after)) for i in items)
    hard = [i for i in items if i["change"] not in ("unknown", "none") and not i.get("soft") and not i.get("loose")]
    for i in hard:
        c = i["change"]
        if c == "value":
            m = _mark(before, i.get("target"))
            key = control_key(m) if m else None
            got = after.values.get(key) if key else None
            want = str(i.get("equals") or "")
            if got is None:
                continue                                   # the value cannot be read: not a miss
            if _norm(got) == _norm(want) or (len(got) >= VALUE_MAX and _norm(want).startswith(_norm(got))):
                continue
            if _norm(want) and _norm(want) in _norm(got):
                return "harmful", f"'{key.split('|', 1)[1]}' holds {got[:70]!r}: more than I wrote", d
            return "missed", f"'{key.split('|', 1)[1]}' holds {got[:70]!r}, not {want[:50]!r}", d
        if c == "visible" and not _seen(str(i.get("text") or ""), after):
            return "missed", f"'{str(i.get('text'))[:50]}' is not on screen", d
        if c == "window":
            w = after.desktop.get(i.get("handle"))
            if not after.desktop.windows:
                continue                                   # the desktop could not be read: not a miss
            if not desk.state_holds(w, str(i.get("state")), i.get("args") or {}):
                return "missed", (f"the window '{(w.title if w else 'that window')[:40]}' is not "
                                  f"{str(i.get('state')).replace('_', ' ')}"), d
            continue
        if c == "app_in_front":
            front = after.desktop.front
            if not after.desktop.windows:
                continue
            fits = front is not None and (front.handle not in before.windows or
                                          desk.find_app(desk.Desktop((front,)), str(i.get("app"))) is not None)
            if not fits:
                return "missed", (f"'{str(i.get('app'))[:30]}' is not in front"
                                  + (f" ('{front.title[:40]}' is)" if front else "")), d
            continue
        if c == "window_opens" and not (d.new_windows or d.window_changed):
            return "missed", "no new window opened", d
        if c == "window_closes" and not (d.window_changed or before.window in d.closed_windows):
            return "missed", "the window is still there", d
        if c == "state":
            m = _mark(before, i.get("target"))
            now_m = next((x for x in after.obs.get("marks") or [] if m and control_key(x) == control_key(m)), None)
            if now_m is not None and str(i.get("state") or "").lower() not in str(now_m.get("state") or "").lower():
                return "missed", f"'{m.get('name')}' is not {i.get('state')}", d
    if not hard:
        if loose_seen:
            return "match", "the words expected are on screen", d
        return "observed", "nothing exact was predicted: observed", d
    return "match", "as predicted", d
