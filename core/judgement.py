"""Eva core -- judgement in her main loop: a plan with checks she cannot talk her way past, and no blind repeats.

The on-screen operator got this on 16 December (core/executor.py). The main loop, which every request goes through
first, still asked the model "what next?" and took its word at the end. Three rules, kept by code:

  1. A PLAN HAS CHECKS. For a job of several parts she writes the parts down, each with how it will show that it is
     done (make_plan). Where a check can be made by looking -- a file exists, contains something, a window is open --
     the framework looks, not the model.
  2. "DONE" IS WHAT THE CHECKS SAY. When she wants to report, every check is run. What is not there goes back to her
     as a fact, twice at most; after that the report itself says what is missing.
  3. NOTHING IS TRIED TWICE UNCHANGED. An action that failed, or changed nothing, is not run again exactly as it was
     while nothing else has changed: she is told what happened last time and must choose another way.

Pure: how to look is passed in (Look), so every rule is tested without a desktop.
"""
import json
import os
import re

from logger import get_logger

log = get_logger(__name__)

MAX_REPAIRS = 2
MAX_PARTS = 12
PLAN_AFTER = 3                    # acting steps without a plan before she is asked for one, once
CHECKS = ("file_exists", "file_missing", "file_contains", "folder_contains", "window_open", "window_closed", "seen")
_TRANSIENT = re.compile(r"\b(?:busy|time[d]?[ -]?out|timeout|try again|temporar|not ready|still (?:loading|starting|open)|429|50[234]|overload)",
                        re.I)
_IGNORED_ARGS = {"reason_no_element", "why", "reason"}


class Look:
    """How things are looked at. Replaced in the checks."""

    def path(self, p):
        return os.path.abspath(os.path.expandvars(os.path.expanduser(str(p))))

    def exists(self, p):
        return os.path.exists(self.path(p))

    def text(self, p, limit=2_000_000):
        with open(self.path(p), encoding="utf-8", errors="replace") as f:
            return f.read(limit)

    def names(self, p):
        return os.listdir(self.path(p))

    def windows(self):
        import desktop_control as dc
        return [w.get("title") or "" for w in dc.list_windows().get("windows", []) if not w.get("is_eva_herself")]


def _flat(text):
    return " ".join(str(text or "").lower().split())


class Judgement:
    """One turn's plan and what was tried. A new one for every request."""

    def __init__(self, look=None):
        self.look = look or Look()
        self.parts = []                 # {"do", "check", "target", "text", "ok", "found"}
        self.tried = {}                 # signature -> {"why", "world", "n"}
        self.world = 0                  # goes up whenever something really changed
        self.acting = self.repairs = 0
        self.asked = False
        self.seen_since = False         # she has looked since her last action

    # ---- the plan ----
    def make_plan(self, parts):
        if isinstance(parts, str):
            try:
                parts = json.loads(parts)
            except ValueError:
                parts = [parts]
        if not isinstance(parts, list) or not parts:
            return {"ok": False, "error": "give parts: a list of {do, check, target, text}"}
        out = []
        for p in parts[:MAX_PARTS]:
            p = p if isinstance(p, dict) else {"do": str(p)}
            do, check = " ".join(str(p.get("do") or "").split())[:160], str(p.get("check") or "seen").strip().lower()
            if not do:
                continue
            if check not in CHECKS and " " in check:
                check, p = "seen", {**p, "text": p.get("text") or p.get("check")}   # said in her own words: she looks
            if check not in CHECKS:
                return {"ok": False, "error": f"check must be one of {', '.join(CHECKS)} (part: {do!r})"}
            target, text = str(p.get("target") or "").strip(), str(p.get("text") or "")
            if check != "seen" and not target:
                return {"ok": False, "error": f"{check} needs a target (a full path, or words of the window's title) (part: {do!r})"}
            if check in ("file_contains", "folder_contains") and not text.strip():
                return {"ok": False, "error": f"{check} needs text (part: {do!r})"}
            out.append({"do": do, "check": check, "target": target, "text": text, "ok": None, "found": ""})
        if not out:
            return {"ok": False, "error": "no part says what to do"}
        self.parts = out
        self.run_checks()
        return {"ok": True, "parts": len(out), "already_true": [p["do"] for p in out if p["ok"] and p["check"] != "seen"]}

    def _one(self, p):
        c, target, text = p["check"], p["target"], p["text"]
        try:
            if c == "file_exists":
                ok = self.look.exists(target)
                return ok, "" if ok else f"{target} is not there"
            if c == "file_missing":
                ok = not self.look.exists(target)
                return ok, "" if ok else f"{target} is still there"
            if c == "file_contains":
                if not self.look.exists(target):
                    return False, f"{target} is not there"
                ok = _flat(text) in _flat(self.look.text(target))
                return ok, "" if ok else f"{target} does not contain {text[:80]!r}"
            if c == "folder_contains":
                names = [n.lower() for n in self.look.names(target)] if self.look.exists(target) else []
                ok = any(text.strip().lower() in n for n in names)
                return ok, "" if ok else f"nothing called {text!r} is in {target}"
            if c in ("window_open", "window_closed"):
                hit = any(_flat(target) in _flat(t) for t in self.look.windows())
                ok = hit if c == "window_open" else not hit
                return ok, "" if ok else (f"no window with {target!r} in its title is open" if c == "window_open"
                                          else f"a window with {target!r} in its title is still open")
        except Exception as e:
            return None, f"could not be checked ({type(e).__name__})"
        return None, "nothing has looked at it yet"

    def run_checks(self):
        for p in self.parts:
            if p["check"] == "seen":
                p["ok"] = True if (self.acting and self.seen_since) else p["ok"]
                p["found"] = "" if p["ok"] else "nobody has looked at the result yet"
            else:
                p["ok"], p["found"] = self._one(p)

    def block(self):
        """The plan as it stands, in front of the model on every call."""
        if not self.parts:
            return ""
        self.run_checks()
        rows = [f"{i}. [{'x' if p['ok'] else ' '}] {p['do']}" + (f"  ({p['found']})" if not p["ok"] and p["found"] else "")
                for i, p in enumerate(self.parts, 1)]
        return ("YOUR PLAN for this request, as the framework sees it now (checked by looking, not by your word):\n"
                + "\n".join(rows) + "\nWork on the first open part. If the plan is wrong, call make_plan again.")

    # ---- each step ----
    @staticmethod
    def _signature(name, args):
        args = {k: v for k, v in (args or {}).items() if k not in _IGNORED_ARGS}
        return name + json.dumps(args, sort_keys=True, default=str)

    def before(self, name, args, acting):
        """A refusal for a blind repeat, or None."""
        if not acting:
            return None
        t = self.tried.get(self._signature(name, args))
        if t is None or t["world"] != self.world:
            return None
        if t["n"] == 1 and _TRANSIENT.search(t["why"]):
            return None                                      # it was busy: once more is reasonable
        log.info(f"Judgement: {name} not repeated unchanged ({t['why'][:80]})")
        return {"ok": False, "repeated": True, "error": (
            f"NOT RUN. You did exactly this already and it did not work: {t['why'][:200]}. Nothing has changed since, so it "
            "would end the same way. Find out why (look at the thing itself, read the error) and do something DIFFERENT: "
            "another tool, another target, or remove what is in the way. If there is no other way, tell the person plainly "
            "what stops you.")}

    def after(self, name, args, acting, result):
        r = result if isinstance(result, dict) else {}
        if r.get("skipped") or r.get("repeated"):
            return
        if not acting:
            if r.get("ok", "error" not in r):
                self.seen_since = True
            return
        failed = r.get("ok") is False or ("error" in r and r.get("ok") is not True)
        nothing = r.get("screen_changed") is False
        if failed or nothing:
            sig = self._signature(name, args)
            t = self.tried.get(sig)
            n = t["n"] + 1 if t and t["world"] == self.world else 1
            self.tried[sig] = {"why": str(r.get("error") or r.get("note") or "nothing on the screen changed"),
                               "world": self.world, "n": n}
            return
        self.acting += 1
        self.world += 1
        self.seen_since = r.get("verified") is True or name == "operate_computer"

    def person_spoke(self):
        self.world += 1                                      # what they say may make the same step right now

    def wants_plan(self):
        """Once, when a job turns out to have several steps and there is no plan."""
        if self.parts or self.asked or self.acting < PLAN_AFTER:
            return None
        self.asked = True
        return ("[system] This job has several steps. Before the next one call make_plan (you can call the next tool in the same "
                "message): every part still to do AND the ones already done, each with the check that will show it is done.")

    # ---- the report ----
    def gaps(self):
        self.run_checks()
        return [p for p in self.parts if not p["ok"]]

    def before_report(self):
        """None when the report may go out; else what to tell her (at most MAX_REPAIRS times)."""
        if not self.parts or self.repairs >= MAX_REPAIRS:
            return None
        gaps = self.gaps()
        if not gaps:
            return None
        self.repairs += 1
        rows = "; ".join(f"\"{p['do']}\" -- {p['found'] or 'not confirmed'}" for p in gaps)
        return (f"[system] Not yet. The checks of your own plan say: {rows}. Finish what is missing (do it differently if it "
                "failed), or look at it if it only has not been looked at. If it cannot be done, say plainly what is missing.")

    def honest(self, reply, admits):
        """The report as it may be said: what the checks still miss is in it, whatever she wrote."""
        if not reply or not self.parts:
            return reply
        gaps = [p for p in self.gaps() if p["check"] != "seen" and p["ok"] is False]
        if not gaps or admits:
            return reply
        what = "; ".join(p["do"][:1].lower() + p["do"][1:] for p in gaps[:3])
        log.warning(f"Judgement: the report leaves out what is missing: {what}")
        done = [p for p in self.parts if p["ok"]]
        return (f"I could not finish all of it. " + (f"{len(done)} of {len(self.parts)} parts are done; " if done else "")
                + f"this one is not: {what}." if len(gaps) == 1 else
                f"I could not finish all of it. These parts are not done: {what}.")
