"""Eva core -- recovering from a step that did not work, without a model call (2026-12-15).

When an operator action fails its check, the old loop told the model only "it did NOT change" and sent the
next step to the bigger model, which often tried the very same thing again (desktop scenario, 2026-12-15:
the Save As file name typed six times into a window that did not have focus). Here, from the tool's own
error and the element trees before and after, the likely CAUSE is worked out and turned into concrete,
DIFFERENT things to try, naming listed controls where it can. A short self-review of the job so far goes
with it -- only after a failure, never after a step that worked, so ordinary steps cost nothing extra.

Pure functions over plain data (the operator's own observations), so the checks drive them directly.
"""
import re
from dataclasses import dataclass, field

_FIELD_ROLES = ("edit", "field", "combo box", "combobox", "text", "document", "search")


@dataclass
class Diagnosis:
    cause: str
    try_instead: list = field(default_factory=list)


def action_key(act):
    """What makes two actions 'the same action' (control, text, keys, url or app)."""
    m = act.get("mark")
    try:
        m = int(str(m).strip("[] ")) if m not in (None, "") else None
    except ValueError:
        m = None
    where = str(act.get("cell") or act.get("find") or act.get("find_image") or "").lower()
    if not where and isinstance(act.get("point"), (list, tuple)) and len(act["point"]) == 2:
        try:
            where = f"{round(float(act['point'][0]) / 20)},{round(float(act['point'][1]) / 20)}"  # ~same spot
        except (TypeError, ValueError):
            where = ""
    return (act.get("action"), m, str(act.get("text") or act.get("keys") or act.get("url") or act.get("app") or ""),
            where)


def _mark(obs, n):
    return next((m for m in (obs or {}).get("marks") or [] if m.get("n") == n), None)


def _fields(obs, limit=3):
    out = [m for m in (obs or {}).get("marks") or []
           if any(r in str(m.get("role") or "").lower() for r in _FIELD_ROLES)]
    return [f"[{m['n']}] {m['role']} '{m.get('name') or ''}'" for m in out[:limit]]


def _similar(obs, target, limit=3):
    """Other listed controls that share a word with the one that did not react."""
    words = {w for w in re.findall(r"[a-z]{3,}", str((target or {}).get("name") or "").lower())}
    if not words:
        return []
    out = [m for m in (obs or {}).get("marks") or [] if m.get("n") != target.get("n")
           and words & set(re.findall(r"[a-z]{3,}", str(m.get("name") or "").lower()))]
    return [f"[{m['n']}] {m['role']} '{m['name']}'" for m in out[:limit]]


def diagnose(act, result, before, after):
    """Why the action most likely did not work, and what to do instead. result is the tool's reply;
    before/after are the element trees around it (after may be None when it could not be read)."""
    kind = act.get("action")
    err = str((result or {}).get("error") or "")
    n = act.get("mark")
    try:
        n = int(str(n).strip("[] ")) if n not in (None, "") else None
    except ValueError:
        n = None
    target = _mark(before, n) if n is not None else None
    label = f"[{n}] {target['role']} '{target['name']}'" if target else (f"[{n}]" if n is not None else "")
    if (result or {}).get("outside"):
        return Diagnosis("the control was outside the window being worked in",
                         ["pick a control from THIS window's list", "or bring the right window to the front first"])
    if after is not None and before is not None and after.get("window") != before.get("window"):
        return Diagnosis(f"another window ('{after.get('title') or 'unknown'}') is in front now",
                         [f"work in '{after.get('title')}' if it belongs to the job (a dialog it opened)",
                          "otherwise close it with its own Close or Cancel button"])
    if "say which box" in err or ("mark" in err and "give" in err):
        return Diagnosis("the action named no control", ["give the number of a listed control"])
    if kind == "type":
        if "did not reach" in err.lower() or "keystrokes went elsewhere" in err.lower():
            tries = []
            if label:
                tries.append(f"click {label} on its own first, then type in the next list")
            else:
                tries.append("click the field first (give its number), then type")
            flds = [f for f in _fields(after or before) if not label or not f.startswith(f"[{n}]")]
            if flds:
                tries.append("or use another input box: " + ", ".join(flds))
            tries.append("or press tab until the field is focused, then type")
            return Diagnosis("the keyboard focus was not in the field, so the text went elsewhere", tries)
    if kind in ("click", "double_click", "right_click") and (result or {}).get("missed") \
            and (act.get("cell") or act.get("point") or act.get("find") or act.get("find_image")):
        # a canvas, 2026-12-15: ~9 in 10 clicks landed where nothing was, and nothing noticed
        spot = (f"cell {act['cell']}" if act.get("cell") else
                f"'{act.get('find') or act.get('find_image')}'" if act.get("find") or act.get("find_image")
                else "that point")
        tries = []
        if act.get("point"):
            tries.append("name a grid cell (or the words on it) instead of a point: those land exactly")
        tries += ["if the app needs one thing chosen before another (select, then act), choose the first thing "
                  "first; if it refused, that action is not allowed there: choose another",
                  "zoom to see what is really there", "or use the keyboard if the window takes keys"]
        why = (f"the click on {spot} changed nothing there" +
               (" (only something elsewhere changed -- a message, not the thing clicked)"
                if result.get("elsewhere") else "") + ": an empty spot, or not where the target is")
        return Diagnosis(why, tries)
    if kind in ("click", "double_click", "right_click"):
        tries = []
        held = str((target or {}).get("state") or "")
        if target and any(s in held for s in ("selected", "checked", "focused")) and "not checked" not in held:
            # it already WAS in that state, so the click could not change it (grocery scenario 2026-12-15:
            # a selected option clicked again and again, and then the wrong one chosen "to make progress")
            return Diagnosis(f"{label} is already {held}: clicking it again changes nothing",
                             ["if it is the one the GOAL asks for, it is done: go on to the next part",
                              "if not, re-read the GOAL and click the control it names"])
        if target and any(r in str(target.get("role") or "").lower() for r in ("list item", "tree item", "row")):
            tries.append(f"double_click {label} (items in lists often need it)")
        sim = _similar(before, target or {})
        if sim:
            tries.append("use a control with the same purpose: " + ", ".join(sim))
        tries.append("use the keyboard instead (enter on the focused control, or the app's shortcut)")
        tries.append("scroll it into view, or close whatever covers it")
        return Diagnosis(f"{label or 'the control'} did not react (disabled, covered, or not the real target)",
                         tries)
    if kind == "scroll":
        return Diagnosis("the scroll moved nothing: this view does not scroll (or not there)",
                         ["everything that can be listed is in the list already: act on a listed control",
                          "scroll a different area (give the mark of the list or panel that scrolls)",
                          "or use look if what you need is drawn, not listed"])
    if kind == "key":
        return Diagnosis(f"the keys '{act.get('keys')}' had no effect in this window",
                         ["click the control that does it, from the list", "or focus the right field first"])
    if kind in ("open_app", "open_url"):
        return Diagnosis(f"opening it failed: {err[:100] or 'no window came up'}",
                         ["check the name or address", "or open it from a control in a window that is already open"])
    if err:
        return Diagnosis(f"the tool reported: {err[:120]}", ["do something different from the last step"])
    return Diagnosis("the step changed nothing on screen", ["do something different from the last step"])


def review(history, failures, ledger=None, limit=4, goal=""):
    """The short self-review that goes into the next prompt -- only while recovering from a failure. It
    starts from the GOAL again: a step that changed nothing is often the right action on the wrong target
    (grocery scenario 2026-12-15: after three misses the wrong delivery slot was chosen to "make progress")."""
    worked = [h for h in history if " -- confirmed" in h or "the window changed" in h][-3:]
    lines = ["RECOVERY (the last step did not work -- review before acting):"]
    if goal:
        lines.append(f"Re-read the GOAL: {str(goal)[:400]}")
        lines.append("Check the control you act on is the one the GOAL names, and look at its state in "
                     "brackets (selected, checked, value) before acting: never pick a different option "
                     "just to make something change.")
    if worked:
        lines.append("Worked so far: " + "; ".join(h.split(" -- ")[0] for h in worked))
    for f in failures[-limit:]:
        lines.append(f"FAILED: {f['what']} -- likely cause: {f['cause']}")
    last = failures[-1] if failures else None
    if last and last.get("try"):
        lines.append("Try instead (pick one): " + " | ".join(last["try"]))
    if failures:
        lines.append("Do NOT repeat a FAILED action on the same screen: it will be refused.")
    plan = (ledger or {}).get("plan") or []
    if plan:
        lines.append("Still to do: " + "; ".join(plan[:4]))
    return "\n".join(lines)
