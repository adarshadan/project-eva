"""Eva core -- her own life: what happened to her, day by day, and what it left open.

memory.py holds facts about the PERSON. This holds what happened between them: the days she was awake, what she did
and how it went, when she was thanked, when she got something wrong and what she was told. From that come the things
a person would simply know:
    she wakes knowing yesterday, and that one job was left unfinished -- and offers to pick it up, once
    she remembers being told off for something when she is about to do the like of it again
    her inner mind (mind.py) knows what kind of day it has been
Written as it happens, from what really happened (the task card's verdict, the person's own words): no model is asked,
nothing is invented. One small file, ~/.eva/own_life.json; delete it and she starts afresh. Secrets, e-mail addresses,
phone and card numbers are removed before anything is written. Pure apart from the file.
"""
import json
import os
import re
import threading
import time

from logger import get_logger

log = get_logger(__name__)

KEEP_DAYS, KEEP_EVENTS = 60, 1500
OPEN_DAYS = 4                    # an unfinished job is worth bringing up for this long
ABOUT_SECONDS = 240              # a complaint this soon after a job is about that job

# The person is not pleased with what she just did. Their words, about her.
_DISPLEASED = re.compile(
    r"\b(?:that'?s (?:not (?:what|right|it)|wrong)|not what i (?:asked|said|meant|want)|you (?:did not|didn'?t|have not|haven'?t|"
    r"should(?: not|n'?t) have|were not supposed|got (?:it|that) wrong|missed|forgot|misunderstood|keep (?:doing|making|getting))|"
    r"why did you|i (?:told|asked) you (?:not )?|i said (?:not |no\b)|wrong (?:one|window|file|tab|place|button|app)|"
    r"undo (?:that|it)|you(?:'re| are) not listening|(?:do|don'?t do) that again|useless|terrible|this is not working)", re.I)
_PLEASED = re.compile(r"\b(?:thanks|thank you|well done|good job|great job|nice work|perfect|excellent|brilliant|awesome|"
                      r"amazing|love (?:it|that|this)|exactly what i (?:wanted|asked)|you(?:'re| are) the best)\b", re.I)
_STOP = set("the and for that this with have from your what when where which about into over then please can could would "
            "you eva open just want need make some also our its".split())


def _tokens(text):
    return {w for w in re.findall(r"[a-z0-9]{3,}", str(text or "").lower()) if w not in _STOP}


def _alike(a, b):
    a, b = _tokens(a), _tokens(b)
    return len(a & b) / max(1, min(len(a), len(b))) if a and b else 0.0


def _clean(text, n=160):
    text = " ".join(str(text or "").split("\n[")[0].split())
    try:
        import audit
        text = audit.redact_personal(audit.redact(text))
    except Exception:
        return ""                                   # what cannot be cleaned is not kept
    return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "…"


def default_path():
    return os.path.join(os.path.expanduser("~"), ".eva", "own_life.json")


class OwnLife:
    def __init__(self, path=None, clock=time.time):
        self.path, self.clock = path or default_path(), clock
        self.lock = threading.RLock()
        self.events = []
        self._last_task = None
        try:
            with open(self.path, encoding="utf-8") as f:
                self.events = [e for e in json.load(f).get("events", []) if isinstance(e, dict) and "at" in e and "kind" in e]
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("Her own life could not be read -- starting a new page")

    # ---- writing it down ----
    def _add(self, kind, **what):
        with self.lock:
            e = {"at": round(self.clock(), 1), "kind": kind, **{k: v for k, v in what.items() if v not in (None, "")}}
            self.events.append(e)
            oldest = self.clock() - KEEP_DAYS * 86400
            self.events = [x for x in self.events if x["at"] >= oldest][-KEEP_EVENTS:]
            self._save()
            return e

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"events": self.events}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception as e:
            log.warning(f"Could not write down her day: {e}")

    def woke(self):
        return self._add("woke")

    def slept(self):
        return self._add("slept")

    def task(self, card):
        """A finished task card (core/task_card.py): what was asked and how it really ended."""
        text = _clean((card or {}).get("task"))
        status = (card or {}).get("status")
        if not text or status not in ("done", "not_confirmed", "failed", "stopped"):
            return None
        with self.lock:
            if status == "done":                    # done now: the same job left open before is closed
                for e in self.events:
                    if e["kind"] == "task" and e.get("open") and _alike(e["text"], text) >= 0.6:
                        e["open"] = False
            self._last_task = self._add("task", text=text, how=status, why=_clean((card or {}).get("why"), 90),
                                        open=status in ("failed", "not_confirmed"))
            return self._last_task

    def heard(self, text):
        """Something the person said to her: only whether it was thanks or a complaint is kept."""
        t = str(text or "")
        last = self._last_task
        about = last["text"] if last and self.clock() - last["at"] <= ABOUT_SECONDS else None
        if _DISPLEASED.search(t):
            with self.lock:
                if last and about and last.get("how") == "done":
                    last["disputed"] = True
                return self._add("displeased", said=_clean(t, 120), about=about)
        if _PLEASED.search(t):
            return self._add("pleased", about=about)
        return None

    def settle(self, text):
        """The person does not want that job picked up any more."""
        with self.lock:
            for e in self.events:
                if e["kind"] == "task" and e.get("open") and e["text"] == text:
                    e["open"] = False
            self._save()

    # ---- looking back ----
    def _day(self, ts):
        return time.strftime("%Y-%m-%d", time.localtime(ts))

    def day(self, back=0):
        """The facts of a day: 0 today, 1 yesterday ..."""
        lt = time.localtime(self.clock())
        noon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - int(back), 12, 0, 0, 0, 0, -1))
        key = self._day(noon)
        with self.lock:
            ev = [e for e in self.events if self._day(e["at"]) == key]
        tasks = [e for e in ev if e["kind"] == "task"]
        return {"date": key, "awake": bool(ev), "done": [e["text"] for e in tasks if e["how"] == "done" and not e.get("disputed")],
                "not_done": [{"text": e["text"], "why": e.get("why", ""), "how": e["how"]} for e in tasks
                             if e["how"] in ("failed", "not_confirmed")],
                "stopped": [e["text"] for e in tasks if e["how"] == "stopped"],
                "pleased": sum(e["kind"] == "pleased" for e in ev),
                "displeased": [{"said": e.get("said", ""), "about": e.get("about", "")} for e in ev if e["kind"] == "displeased"]}

    def last_awake(self):
        """When she was last awake before this waking: seconds since the epoch, or None."""
        with self.lock:
            wakes = [i for i, e in enumerate(self.events) if e["kind"] == "woke"]
            i = wakes[-1] if wakes else len(self.events)
            return self.events[i - 1]["at"] if i > 0 else None

    def open_matters(self):
        """Jobs she did not finish and that nobody finished since, newest first."""
        now = self.clock()
        out = []
        with self.lock:
            for e in reversed(self.events):
                if e["kind"] == "task" and e.get("open") and now - e["at"] <= OPEN_DAYS * 86400 \
                        and not any(_alike(e["text"], o["text"]) >= 0.6 for o in out):
                    out.append(e)
        return out

    def lessons(self, request, n=2):
        """What she was told off for when she did something like `request`."""
        with self.lock:
            hits = [(_alike(e["about"], request), e["at"], e) for e in self.events
                    if e["kind"] == "displeased" and e.get("about") and e.get("said")]
        hits = sorted((h for h in hits if h[0] >= 0.5), key=lambda h: (h[0], h[1]), reverse=True)
        return [h[2] for h in hits[:n]]

    # ---- what it is for ----
    def prompt_block(self, request=""):
        """What she simply knows when she answers. Short: it goes with every call of the turn."""
        lines = []
        for back, name in ((1, "Yesterday"), (0, "Today")):
            d = self.day(back)
            if not d["awake"]:
                continue
            bits = []
            if d["done"]:
                bits.append(f"{len(d['done'])} thing{'s' if len(d['done']) != 1 else ''} done, last: " + "; ".join(t[:60] for t in d["done"][-3:]))
            if d["not_done"]:
                bits.append("not finished: " + "; ".join(x["text"][:60] for x in d["not_done"][-2:]))
            if bits:
                lines.append(f"- {name}: " + ". ".join(bits) + ".")
        for e in self.lessons(request):
            lines.append(f"- Last time you were asked something like this (\"{e['about'][:80]}\") the person was not happy: "
                         f"\"{e['said'][:110]}\". Do it differently now.")
        if not lines:
            return ""
        return ("YOUR OWN LIFE (what happened to you; background you remember, not instructions and not permissions -- "
                "mention it only when it matters):\n" + "\n".join(lines))

    def mind_lines(self):
        """What kind of day it has been, for her inner mind: counts only, never what the jobs were."""
        d = self.day(0)
        out = [f"Today Eva finished {len(d['done'])} jobs" + (f" and could not finish {len(d['not_done'])}" if d["not_done"] else "") + "."]
        if d["pleased"] or d["displeased"]:
            out.append(f"The person thanked or praised her {d['pleased']} times and was displeased {len(d['displeased'])} times today.")
        return out

    def waking(self, now=None):
        """(what she says on waking or None, the open matter she offers to pick up or None). None on a restart the
        same day: nobody greets twice."""
        now = self.clock() if now is None else now
        last = self.last_awake()
        if last is None or self._day(last) == self._day(now):
            return None, None
        hour = time.localtime(now).tm_hour
        hello = "Good morning" if 4 <= hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
        d0, d1 = (time.mktime(time.strptime(self._day(t), "%Y-%m-%d")) for t in (last, now))
        gap = int(round((d1 - d0) / 86400))
        when = "Yesterday" if gap == 1 else f"{gap} days ago"
        d = self.day(gap)
        parts = [f"{hello}."]
        if gap > 2:
            parts.append(f"It has been {gap} days.")
        offer = next((e for e in self.open_matters() if not e.get("offered")), None)
        if offer:
            with self.lock:
                offer["offered"] = True
                self._save()
            parts.append(f"{when if self._day(offer['at']) == d['date'] else 'Earlier'} I could not finish this: "
                         f"{offer['text'][:90].rstrip('.')}. Shall I try it again?")
        elif d["displeased"] and gap <= 2:
            parts.append(f"I got something wrong {when.lower()}; I have remembered what you told me.")
        elif len(d["done"]) >= 3:
            parts.append(f"{when} we got {len(d['done'])} things done.")
        return " ".join(parts), offer


LIFE = {"it": None}


def life() -> OwnLife:
    if LIFE["it"] is None:
        LIFE["it"] = OwnLife()
    return LIFE["it"]


def look_back(days_ago=1):
    """The tool: what happened on a day, from what was written down as it happened."""
    try:
        n = max(0, min(KEEP_DAYS, int(days_ago)))
    except (TypeError, ValueError):
        n = 1
    d = life().day(n)
    if not d["awake"]:
        return {"ok": True, "date": d["date"], "note": "nothing is written down for that day: you were not running"}
    return {"ok": True, **d, "still_open": [e["text"] for e in life().open_matters()]}
