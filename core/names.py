"""Eva core -- names the recogniser cannot know: the programs on this PC, and words the person has spelled for her.

"Open the cloud desktop" is right English and the wrong thing: there is a program called Claude here. A word that
SOUNDS like a known name (same consonants, other letters), said where a name belongs ("open ...", "... game"), is put
right, and the model is told what was heard. Spelled once, learnt for good: "Wardle, W. O. R. D. L. E." teaches the
name and what it was misheard as (~/.eva/names.json). No name is built in (the person, 2026-12-22: "no logic specific to
any particular thing"): they come from the programs on this PC, from what she has written herself, and from spelling.
"""
import difflib
import json
import os
import re
import threading

from logger import get_logger

log = get_logger(__name__)

_ASK = r"open|launch|start|run|play|close|quit|focus|show|minimi[sz]e|maximi[sz]e|restore|find|switch to|go to|bring up|meant?|mean|said"
_THING = r"game|app|application|desktop|window|tab|website|site|program|puzzle|page|code"
_WORD = re.compile(r"[A-Za-z][A-Za-z']*")
_BEFORE = re.compile(rf"\b(?:{_ASK})\b(?:\W+(?:up|the|a|an|my|that|this|me|for|to|please))*\W*$", re.I)
_ENDS = re.compile(r"^\W*(?:$|(?:and|or|please|for|on|in|to|then|now|with|by|not|but|again|so|from)\b)", re.I)   # nothing it could describe
_AFTER = re.compile(rf"^\W*(?:\w+\W+)?(?:{_THING})\b", re.I)


def sound(word: str) -> str:
    """The consonants as heard: "cloud", "clot" and "Claude" are all KLT, "waddle", "wardle" and "Wordle" all WDL."""
    w = re.sub(r"[^a-z]", "", str(word or "").lower())
    for a, b in (("ph", "f"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("wh", "w"), ("gh", "g")):
        w = w.replace(a, b)
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k").replace("q", "k").replace("z", "s")
    w = re.sub(r"(?<=[aeiouy])r(?=[^aeiouy]|$)", "", w)            # Indian and British English: no r after a vowel
    head = "A" if w[:1] in tuple("aeiou") else ""
    bones = re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouy]", "", w))
    if len(bones) > 1:                                             # the last sound is said soft or hard: clot, cloud
        bones = bones[:-1] + {"d": "t", "b": "p", "g": "k", "v": "f"}.get(bones[-1], bones[-1])
    return head + bones.upper()


def _path():
    return os.path.join(os.path.expanduser("~"), ".eva", "names.json")


class Names:
    def __init__(self, common=(), path=None):
        self.path, self.lock = path, threading.Lock()
        self.words = {w.lower(): w for w in common}         # lower case -> as written
        self.learnt, self.misheard = {}, {}                 # spelled by the person; what was heard -> which name
        self.loaded = False

    # ---- where the names come from ----
    def load(self, programs=()):
        with self.lock:
            for title in programs:
                first = _WORD.match(str(title or ""))
                if first and len(first.group()) >= 5:
                    self.words.setdefault(first.group().lower(), first.group())
            if not self.loaded:
                self.loaded = True
                try:
                    d = json.load(open(self.path or _path(), encoding="utf-8"))
                    self.learnt.update({str(k): str(v) for k, v in d.get("names", {}).items()})
                    self.misheard.update({str(k): str(v) for k, v in d.get("misheard", {}).items()})
                except (OSError, ValueError):
                    pass

    def written(self, text):
        """What she wrote herself: a word with a capital in the middle of a sentence is a name, spelled right."""
        for m in re.finditer(r"(?<=[a-z,] )[A-Z][A-Za-z]{4,}\b", str(text or "")):
            self.words.setdefault(m.group().lower(), m.group())

    def warm(self):
        def work():
            self.load()
            try:
                import app_resolver
                self.load([n for n, _ in app_resolver._start_menu_shortcuts()])
                self.load([n for n, _ in app_resolver._store_apps()])
            except Exception:
                log.info("The programs' names could not be read")
        threading.Thread(target=work, name="eva-names", daemon=True).start()

    def _save(self):
        try:
            p = self.path or _path()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p + ".part", "w", encoding="utf-8") as f:
                json.dump({"names": self.learnt, "misheard": self.misheard}, f, ensure_ascii=False, indent=1)
            os.replace(p + ".part", p)
        except OSError:
            log.warning("Could not keep the name that was spelled")

    # ---- using them ----
    def known(self, word):
        w = word.lower()
        return self.words.get(w) or self.learnt.get(w)

    def match(self, word):
        """The name `word` was meant to be, or None. Called only where a name belongs."""
        w = word.lower()
        if self.known(w):
            return None
        if w in self.misheard:
            return self.known(self.misheard[w])
        s = sound(w)
        if len(w) < 4 or len(s) < 2:
            return None
        near = [n for n in {**self.words, **self.learnt}.values()
                if sound(n) == s and n[0].lower() == w[0] and abs(len(n) - len(w)) <= 2]
        return max(near, key=lambda n: difflib.SequenceMatcher(None, n.lower(), w).ratio()) if near else None

    def learn(self, spelled, heard=""):
        """The person spelled a word: it is a name from now on, and `heard` is how it was misheard."""
        w = spelled.lower()
        if not 4 <= len(w) <= 20:
            return None
        with self.lock:
            name = self.learnt.setdefault(w, self.words.get(w) or spelled.capitalize())
            h = heard.lower()
            if h and h != w and difflib.SequenceMatcher(None, h, w).ratio() >= 0.5:
                self.misheard[h] = w
            self._save()
        log.info(f"Name learnt: {name}" + (f" (heard as {heard!r})" if heard else ""))
        return name

    def put_right(self, text):
        """(text, [(heard, name)])"""
        from core.hearing import SPELLED
        text, changed = str(text or ""), []

        def spelled(m):
            letters = re.sub(r"[^A-Za-z]", "", m.group("run"))
            name = self.learn(letters, m.group("heard") or "")
            if not name:
                return m.group(0)
            if m.group("heard") and m.group("heard").lower() != name.lower():
                near = difflib.SequenceMatcher(None, m.group("heard").lower(), name.lower()).ratio() >= 0.5
                if not near:
                    return f'{m.group("heard")} {name}'
                changed.append((m.group("heard"), name))
            return name
        text = re.sub(r"(?:(?P<heard>[A-Za-z']{2,})\W+)?(?P<run>" + SPELLED.pattern + ")", spelled, text, flags=re.I)
        out, at = [], 0
        for m in _WORD.finditer(text):
            rest = text[m.end():]
            if not (_AFTER.search(rest) or (_BEFORE.search(text[:m.start()]) and _ENDS.search(rest))):
                continue
            name = self.match(m.group())
            if name:
                out += [text[at:m.start()], name]
                at = m.end()
                changed.append((m.group(), name))
        return "".join(out) + text[at:], changed


NAMES = Names()
