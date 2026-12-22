"""Eva core -- she starts talking while she is still working out the rest, as people do.

Before 2026-12-22 a reply was spoken only once the model had written all of it: a ten-second answer was ten
seconds of silence. LiveReply reads the reply as it is written and says its opening sentences at once.

What may NOT be said early is anything a later check could take back. Those checks (core/agent.py) act on claims
("I've opened it") and on private planning that leaked into the answer, so a sentence that claims something was
done, or looks like planning, code or a stage direction, closes the early speech: the whole reply then goes the
old way. Long replies keep their rule too: at most the opening two sentences are said, unless she chose
"[read aloud]".
"""
import re

import config
from logger import get_logger

log = get_logger(__name__)

MAX_SENTENCES = 2
# Up to a sentence end that is followed by the start of the next sentence.
_END = re.compile(r"[.!?…]+[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])")
_ABBREVIATION = re.compile(r"(?:\b(?:mr|mrs|ms|dr|prof|st|vs|etc|e\.g|i\.e|no|approx|inc|ltd|jr|sr|dept|fig)|\b[A-Za-z]|"
                           r"(?:^|\s)\d+)\.$", re.I)
_PLANNING = re.compile(r"^(?:we|i)\s+(?:need to|should|could|must|have to)\b|^let'?s\b|^(?:the )?user\b|^probably\b|^not sure\b",
                       re.I)
_MACHINERY = re.compile(r"[{}<>]|\b[a-z]+_[a-z_]+\b|```")
_LIST = re.compile(r"^\s*(?:\d+[.)]|[-*•#|])\s")


def _norm(text):
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def split_sentences(text):
    out, start = [], 0
    for m in _END.finditer(text):
        s = text[start:m.end()].strip()
        if _ABBREVIATION.search(s):
            continue
        out.append(s)
        start = m.end()
    tail = text[start:].strip()
    return out, tail, start


class LiveReply:
    """One turn's early speech. say(sentence) speaks it; feel(word) is her leading "[proud]"."""

    def __init__(self, say, feel=None, stopped=None):
        self._say, self._feel = say, feel
        self._stopped = stopped or (lambda: False)
        self.spoken = []                  # sentences said early, this turn
        self.felt = False                 # her feeling was already shown for the current call
        self.begin()

    # ---- one model call ----
    def begin(self):
        """A new model call: its text starts from nothing."""
        self._buf, self._reasoning, self._said_now, self._chars = "", "", 0, 0
        self._closed = self._opened = self._aloud = self.felt = False
        return self

    def restart(self):
        """The call failed and is being made again. What was said stays said; the second attempt may word it
        differently, so nothing more is said early."""
        began = bool(self._said_now)
        felt = self.felt
        self.begin()
        self._closed, self.felt = began, felt

    def reasoning(self, piece):
        if len(self._reasoning) < 400:
            self._reasoning += piece

    def feed(self, piece):
        if self._closed:
            return
        self._buf += piece
        if not self._opened and not self._open():
            return
        while not self._closed:
            sentence, rest = self._next()
            if sentence is None:
                return
            self._buf = rest
            self._offer(sentence)

    def _close(self, why):
        self._closed = True
        log.debug(f"Early speech closed: {why}")

    def _open(self):
        """The reply's first characters: her feeling and "[read aloud]" are taken off, anything odd closes."""
        from core import feeling, longform
        t = self._buf.lstrip()
        if not t:
            return False
        if t[0] == "[" and "]" not in t:
            if len(t) > 40:
                self._close("starts with a bracket")
            return False
        aloud, t = longform.take_aloud(t)
        word, t = feeling.take(t)
        if not aloud:
            aloud, t = longform.take_aloud(t)
        t = t.lstrip()
        if word and not self.felt and self._feel is not None:
            self.felt = True
            self._feel(word)
        self._aloud = self._aloud or aloud
        self._buf = t
        if not t:
            return False                   # only the tag has arrived so far
        if t[0] == "[" and "]" not in t and len(t) <= 40:
            return False
        if t[0] in "[(<{":
            self._close("not speech")
            return False
        if len(t) < 12 and "\n" not in t:
            return False
        lead = min(len(t), len(self._reasoning), 40)
        if lead >= 12 and t[:lead] == self._reasoning.lstrip()[:lead]:
            self._close("the answer repeats her private thinking")
            return False
        self._opened = True
        return True

    def _next(self):
        head, nl, after = self._buf.partition("\n")
        done, _tail, _start = split_sentences(head)
        if done:
            s = done[0]
            at = self._buf.find(s) + len(s)
            return s, self._buf[at:].lstrip(" ")
        if nl:
            h = head.strip()
            if h and h[-1] in ".!?…":
                return h, "\n" + after if not self._aloud else after.lstrip("\n")
            if not h and self._aloud:
                return None, self._buf if not after.strip() else self._skip(after)
            self._close("a list or a new paragraph")
        return None, self._buf

    def _skip(self, after):
        self._buf = after.lstrip("\n")
        return self._buf

    def _offer(self, sentence):
        from core import longform
        from core.agent import _CLAIM, _HEDGE, clean_reply
        if self._stopped():
            return self._close("stopped, or the person is speaking")
        if _LIST.match(sentence) and not self._aloud:
            return self._close("a list")
        if _PLANNING.match(sentence) or _MACHINERY.search(sentence):
            return self._close("looks like planning")
        if _CLAIM.search(sentence) and not _HEDGE.search(sentence):
            return self._close("claims something was done: checked first")
        if not longform._FILLER.sub("", " " + sentence).strip():
            return self._close("a closing pleasantry")
        line = clean_reply(sentence)
        if not line:
            return self._close("nothing to say")
        cap = int(getattr(config, "SPOKEN_MAX_CHARS", 240) or 240)
        if not self._aloud and (self._said_now >= MAX_SENTENCES or self._chars + len(line) > cap):
            return self._close("enough of a long reply")
        self._said_now += 1
        self._chars += len(line) + 1
        self.spoken.append(line)
        self._say(line)

    # ---- the finished reply ----
    def remaining(self, said):
        """What is still to be said of the finished line `said`."""
        if not self.spoken or not said:
            return said or ""
        if said.strip() == "Here you go." and self._said_now:
            return ""
        done = {_norm(s) for s in self.spoken}
        out = []
        for para in said.split("\n"):
            full, tail, _ = split_sentences(para)
            keep = [s for s in full + ([tail] if tail else []) if _norm(s) not in done]
            if keep:
                out.append(" ".join(keep))
        return "\n".join(out).strip()
