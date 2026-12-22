"""Eva's ear: who said each phrase, whether it was meant for her, and which turns reach her brain.

Pure (numpy, no Qt, no devices): voice.py feeds it live, tools/audio_eval/harness.py feeds it the test set,
both through Ear.hear(). The design is docs/hearing-design.md. Nothing here names an app, a clip or a sentence;
the rules are about sound (what she played, the owner's voice print, phone-band audio, loudness) and about the
shape of what was said (her name, a request, a question, an answer to her).

    ear = Ear()
    ear.enrol(pcm, rate)                          # the owner's voice (and later every phrase she acts on)
    ear.played(t0, pcm, rate, text)               # what she said aloud, from t0 (same clock as phrases)
    for turn in ear.hear(Phrase(t0, t1, pcm, rate, text, arrived)): ...   # turns ready now
    for turn in ear.tick(now): ...                # a held, unfinished turn whose wait is over
"""
import json
import collections
import re
import threading
from dataclasses import dataclass, field

import numpy as np

SR = 16000
NAME = re.compile(r"\b(?:hey |hi |ok |okay )?(?:eva|ava|eve|iva|evah|ева)\b", re.IGNORECASE)

FOLLOW_UP_SECONDS = 8.0       # an answer to her this soon after she finished is meant for her
COMPANY_SECONDS = 30.0        # someone else heard this recently: the owner may be talking to them
WITH_HER_SECONDS = 45.0       # the owner spoke to her this recently: they are in the middle of something together
JOIN_SECONDS = 3.0            # an unfinished phrase waits this long for its rest
ECHO_LAG = 0.5                # her voice reaches the microphone up to this late
OVERHEARD_KEEP = 6
HOLD_MAX = 30.0               # a held turn never waits longer than this for its rest
OVER_HER_SECONDS = 0.3        # this much sound beyond what her own output explains: someone spoke over her
LEARN_MIN_SECONDS = 1.0       # the owner's voice is learnt only from phrases with this much speech

_SELF_START = re.compile(r"^(?:i|i'm|im|i am|i'll|ill|i will|i've|i was|i told|i think|i guess|i don't|i dont|"
                         r"i didn't|i forgot|we|we're|we'll|let's|lets|oh|ugh|yeah|"
                         r"honestly|sorry|my|"
                         r"that's|thats|that sounds|it was|it's|its|this is|no i|no,? i|right,? and)\b", re.I)
_SELF_ANY = re.compile(r"\b(?:did|was|were|do|am|should|have) i\b|\bwhere (?:did|do|was) i\b", re.I)
_REQUEST = re.compile(r"^(?:please |can you|could you|would you|will you|i need you|i want you|i'd like you|"
                      r"i want to know|i'd like to know|i need to know|i want|i need|i'd like|tell me|show me|"
                      r"let me know|help me)", re.I)
_QUESTION = re.compile(r"^(?:what|what's|whats|how|who|who's|when|where|which|why|is|are|can|could|would|will|"
                       r"do|does|did|should|shall)\b", re.I)
_YOU = re.compile(r"\byou\b|\byour\b", re.I)


def words(text):
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def says_name(text):
    return bool(NAME.search(text or ""))


def without_name(text):
    return NAME.sub(" ", text or "").strip(" ,.!?")


_FILLER = re.compile(r"^(?:(?:hmm+|mm+|um+|uh+|er+|erm|ah+|okay so|ok so|so|well|alright|right|okay|ok|"
                     r"let me think|let me see)[\s,.!?]+)+", re.I)
_OPENER = re.compile(r"^(?:please |can you|could you|would you|will you|i want you to|i need you to|i'd like you to|"
                     r"i want to|i need to|i'd like to|help me)\b", re.I)


def strip_filler(text):
    return _FILLER.sub("", (text or "").strip() + " ").strip()


def unfinished_request(text):
    """A request opener that stops on its verb ("can you open", "I'd like you to find"): the object follows."""
    t = re.sub(r"[^\w' ]+", " ", strip_filler(without_name(text)).lower()).split()
    if len(t) < 2 or len(t) > 6:
        return False
    return bool(_OPENER.match(" ".join(t))) and t[-1] not in {"it", "that", "this", "them", "please", "now",
                                                                "again", "up", "down", "on", "off", "back"}


def _closed(text):
    """The recogniser heard the sentence end: it wrote a full stop or a question mark after a whole sentence. "...the
    Wi-Fi name which I'm connected to." was held back 7 s for a rest that never came (2026-12-22 15:42)."""
    return bool(re.search(r"[.?!]$", (text or "").strip())) and len(words(text)) >= 6


def request_like(text):
    """A request or a question to an assistant, not thinking aloud nor a remark about oneself."""
    t = re.sub(r"^[\s,.!?]+", "", strip_filler(without_name(text))).lower()
    if not t:
        return False
    if _REQUEST.match(t):
        return True
    if _SELF_ANY.search(t):
        return False
    if _QUESTION.match(t):
        return True
    if _SELF_START.match(t):
        return False
    return True                 # an imperative or a short command ("open the report", "louder", "the second one")


def sentences(text):
    return [x.strip() for x in re.split(r"(?<=[.?!])\s+", text or "") if x.strip()]


def request_tail(text):
    """A remark then a request in one breath ("Honestly, I have no idea. Read me the last email."):
    the request, from its sentence on; "" when no later sentence is one."""
    parts = sentences(text)
    for i in range(1, len(parts)):
        if request_like(parts[i]):
            return " ".join(parts[i:])
    return ""


def minus_words(text, said_lines):
    """text without the words she said (longest common run alignment, in order): what someone else said."""
    toks = (text or "").split()
    low = [re.sub(r"[^a-z0-9']", "", t.lower()) for t in toks]
    said = [w for line in said_lines for w in words(line)]
    if not toks or not said:
        return text or ""
    n, m = len(low), len(said)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if low[i] and low[i] == said[j] else max(dp[i + 1][j], dp[i][j + 1])
    keep, i, j = [], 0, 0
    while i < n:
        if j < m and low[i] and low[i] == said[j]:
            i, j = i + 1, j + 1
        elif j < m and dp[i][j + 1] >= dp[i + 1][j]:
            j += 1
        else:
            keep.append(toks[i])
            i += 1
    return " ".join(keep).strip(" ,.")


# ---- sound -------------------------------------------------------------------------------------------------
def to16k(pcm, rate):
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) if isinstance(pcm, (bytes, bytearray)) else \
        np.asarray(pcm, dtype=np.float32)
    if rate != SR and len(x):
        n = int(len(x) * SR / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


_MEL = None


def _mel():
    global _MEL
    if _MEL is None:
        nfft, nb = 512, 32
        hz = lambda m: 700 * (10 ** (m / 2595) - 1)            # noqa: E731
        mel = lambda f: 2595 * np.log10(1 + f / 700)            # noqa: E731
        edges = hz(np.linspace(mel(80), mel(7600), nb + 2))
        bins = np.fft.rfftfreq(nfft, 1 / SR)
        fb = np.zeros((nb, len(bins)), np.float32)
        for i in range(nb):
            lo, c, hi = edges[i], edges[i + 1], edges[i + 2]
            fb[i] = np.clip(np.minimum((bins - lo) / (c - lo), (hi - bins) / (hi - c)), 0, None)
        _MEL = fb
    return _MEL


def frames(x, size=400, hop=160):
    if len(x) < size:
        return np.zeros((0, size), np.float32)
    n = 1 + (len(x) - size) // hop
    idx = np.arange(size)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


def spectrum(x):
    f = frames(x)
    if not len(f):
        return f, np.zeros(0)
    p = np.abs(np.fft.rfft(f * np.hanning(f.shape[1]), 512)) ** 2
    e = np.sqrt((f ** 2).mean(axis=1))
    return p, e


def voiced(e, peak_share=0.12):
    """Frames with speech in them: well above the phrase's own quiet floor (and, by default, not far below
    its loudest voice; split_speakers lowers that, so a quieter second voice still counts)."""
    if not len(e):
        return e > 0
    floor = np.percentile(e, 15)
    peak = np.percentile(e, 95)
    return e > max(floor * 3.0, peak * peak_share)


@dataclass
class Sound:
    """What the sound of a phrase says about its speaker."""
    level: float = 0.0            # 90th percentile frame loudness (int16 units)
    high: float = 0.0             # share of the voiced energy above 3.8 kHz (a phone call has almost none)
    print_: np.ndarray = None     # voice print: the spectral shape of the voiced frames, loudness removed
    seconds: float = 0.0
    embedding: np.ndarray = None  # the speaker model's voice print (None when it is unavailable)
    voiced_seconds: float = 0.0


def listen(pcm, rate=SR, speaker_model=True):
    x = to16k(pcm, rate)
    p, e = spectrum(x)
    s = Sound(seconds=len(x) / SR)
    if not len(e):
        return s
    v = voiced(e)
    s.level = float(np.percentile(e[v], 90)) if v.sum() else float(np.percentile(e, 90))   # the voice, not the gaps
    if v.sum() < 5:
        return s
    pv = p[v]
    bins = np.fft.rfftfreq(512, 1 / SR)
    speech = pv[:, (bins >= 300) & (bins <= 3400)].sum(axis=1)
    hi = pv[:, (bins >= 3800) & (bins <= 7600)].sum(axis=1)
    s.high = float(np.percentile(hi / (speech + hi + 1e-9), 90))   # the brightest sounds ("s", "f", "t")
    s.voiced_seconds = float(v.sum() * 0.01)
    lm = np.log(pv @ _mel().T + 1e-6)
    lm -= lm.mean(axis=1, keepdims=True)                  # loudness removed: the shape is the voice
    vec = np.concatenate([lm.mean(axis=0), lm.std(axis=0)])
    s.print_ = vec / (np.linalg.norm(vec) + 1e-9)
    if speaker_model and s.voiced_seconds >= PRINT_MIN_SECONDS:
        s.embedding = SPEAKER.embed(x)
    return s


# ---- voice prints: a pretrained speaker model (wespeaker ResNet34, ONNX, run locally) -------------------------
SPEAKER_MODEL = "wespeaker_en_voxceleb_resnet34.onnx"
SPEAKER_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
               "wespeaker_en_voxceleb_resnet34.onnx")
SPEAKER_SHA256 = "6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8"
SPEAKER_SURE = 0.58           # the same voice's lowest: clearly the owner, however quiet (across the room, another mic)
SPEAKER_NEW_MIC_MIN = 0.20    # a microphone the owner was never heard on changes the voice print too: only a voice that
#                               is plainly another one is turned away, until she has learnt the owner here
SPEAKER_SAME_MIN = 0.43       # from enrolment voices only: midway between other voices' median likeness (0.29)
#                               and the same voice's lowest (0.58). Hearing someone else as the owner costs
#                               less than dropping the owner's request, so the line sits low.


class SpeakerModel:
    """Loads once, lazily. Missing or not matching its checksum: unavailable (the spectral print is used)."""

    def __init__(self, folder=None):
        import os
        self.path = os.path.join(folder or os.path.join(os.path.expanduser("~"), ".eva", "models"), SPEAKER_MODEL)
        self.session, self.failed, self.lock = None, False, threading.Lock()
        self.fb = None
        self.cache = {}

    def _load(self):
        import hashlib
        import os
        with self.lock:
            if self.session is not None or self.failed:
                return self.session
            try:
                if not os.path.exists(self.path):
                    import urllib.request
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    tmp = self.path + ".part"
                    with urllib.request.urlopen(SPEAKER_URL, timeout=60) as r, open(tmp, "wb") as f:
                        f.write(r.read())
                    os.replace(tmp, self.path)
                h = hashlib.sha256()
                with open(self.path, "rb") as f:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        h.update(block)
                if h.hexdigest() != SPEAKER_SHA256:
                    raise ValueError("the speaker model does not match its checksum")
                import onnxruntime as ort
                self.session = ort.InferenceSession(self.path, providers=["CPUExecutionProvider"])
            except Exception:
                self.failed = True
            return self.session

    def _filterbank(self, n=80, nfft=512):
        if self.fb is None:
            mel = lambda f: 1127 * np.log(1 + f / 700.0)        # noqa: E731
            pts = np.linspace(mel(20.0), mel(SR / 2), n + 2)
            bins = mel(np.arange(nfft // 2 + 1) * SR / nfft)
            fb = np.zeros((n, nfft // 2 + 1), np.float32)
            for i in range(n):
                lo, c, hi = pts[i], pts[i + 1], pts[i + 2]
                fb[i] = np.clip(np.minimum((bins - lo) / (c - lo), (hi - bins) / (hi - c)), 0, None)
            self.fb = fb
        return self.fb

    def embed(self, x):
        """x: float samples at 16 kHz in int16 units -> unit vector, or None. The same sound is printed once."""
        sess = self._load()
        if sess is None or len(x) < SR * 0.4:
            return None
        import hashlib
        key = hashlib.sha1(np.ascontiguousarray(x, dtype=np.float32).tobytes()).hexdigest()
        with self.lock:
            hit = self.cache.get(key)
        if hit is not None:
            return hit
        e = self._embed(sess, x)
        with self.lock:
            self.cache[key] = e
            while len(self.cache) > 256:
                self.cache.pop(next(iter(self.cache)))
        return e

    def _embed(self, sess, x):
        f = frames(x.astype(np.float32))
        f = f - f.mean(axis=1, keepdims=True)
        f = np.concatenate([f[:, :1] * 0.03, f[:, 1:] - 0.97 * f[:, :-1]], axis=1)
        win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
        p = np.abs(np.fft.rfft(f * win, 512)) ** 2
        m = np.log(np.maximum(p @ self._filterbank().T, 1.1920929e-07))
        m -= m.mean(axis=0, keepdims=True)
        e = sess.run(None, {"feats": m[None].astype(np.float32)})[0][0]
        return e / (np.linalg.norm(e) + 1e-9)


SPEAKER = SpeakerModel()


class OwnerVoice:
    """The owner's voice, learnt from enrolment and from phrases she acted on."""

    def __init__(self):
        self.prints, self.levels, self.highs = [], [], []
        self.embeds = []
        self.device, self.by_device = "", {}      # microphone -> levels heard on it

    def on_device(self, name):
        """How loud the owner is depends on the microphone. 2026-12-22: 6663 had been learnt on the earbuds; on the
        laptop's own microphone the same voice reached about 500, so the owner was taken for someone far away and
        ignored, twice. The voice itself (prints, embeds) is the same on both."""
        name = str(name or "")
        if name == self.device:
            return
        if self.device:
            self.by_device[self.device] = self.levels
        self.device, self.levels = name, list(self.by_device.get(name, []))

    def learn_embedding(self, e):
        if e is not None:
            self.embeds = (self.embeds + [e])[-40:]

    def same_voice(self, e):
        if e is None or not self.embeds:
            return None
        c = np.mean(self.embeds, axis=0)
        c /= np.linalg.norm(c) + 1e-9
        return float(c @ e)

    @property
    def known(self):
        return bool(self.prints) or bool(self.embeds)

    def learn(self, s: Sound):
        self.learn_embedding(s.embedding)
        if s.print_ is None:
            return
        self.prints = (self.prints + [s.print_])[-40:]
        self.levels = (self.levels + [s.level])[-40:]
        self.highs = (self.highs + [s.high])[-40:]

    def likeness(self, s: Sound):
        if not self.known or s.print_ is None:
            return None
        c = np.mean(self.prints, axis=0)
        c /= np.linalg.norm(c) + 1e-9
        return float(c @ s.print_)

    def level(self):
        return float(np.median(self.levels)) if self.levels else None

    def save(self, path):
        try:
            import os
            os.makedirs(os.path.dirname(path), exist_ok=True)
            np.savez(path + ".tmp.npz", embeds=np.array(self.embeds or np.zeros((0, 256))),
                     prints=np.array(self.prints or np.zeros((0, 64))), levels=np.array(self.levels),
                     highs=np.array(self.highs), by_device=np.array(json.dumps(
                         {k: [float(x) for x in v] for k, v in {**self.by_device, self.device: self.levels}.items() if k})))
            os.replace(path + ".tmp.npz", path)
        except Exception:
            pass

    def load(self, path):
        try:
            d = np.load(path)
            self.embeds = [e for e in d["embeds"]]
            self.prints = [p for p in d["prints"]]
            self.highs = list(d["highs"])
            # Levels from before microphones were told apart belong to an unknown one: not used.
            self.by_device = json.loads(str(d["by_device"])) if "by_device" in d else {}
            self.levels = list(self.by_device.get(self.device, []))
        except Exception:
            pass

    def high(self):
        return float(np.median(self.highs)) if self.highs else None


PRINT_MIN_SECONDS = 0.8       # a voice print from less speech than this is not trusted
LIKENESS_MIN = 0.90           # set from enrolment voices only (owner vs other voices), never from the test clips
FAINT = 0.30                  # far fainter than the owner's voice: someone further away, or a speaker


SPLIT_GAP_SECONDS = 0.2       # a pause this long inside a phrase is where another voice may take over


def split_speakers(pcm, rate):
    """Where the voice changes inside one phrase (two people taking turns with short gaps, which the pause
    rule keeps as one phrase). Cuts at the phrase's inner pauses, prints each piece's voice, and splits where
    neighbouring pieces are different voices. -> [(start, end)] in samples of `rate`; one piece when unsure."""
    x = to16k(pcm, rate)
    _p, e = spectrum(x)
    whole = [(0, len(pcm) // 2 if isinstance(pcm, (bytes, bytearray)) else len(pcm))]
    if len(e) < 200 or SPEAKER._load() is None:
        return whole
    v = voiced(e, peak_share=0.02)
    gap = int(SPLIT_GAP_SECONDS * 100)
    cuts, run = [], 0
    for i, on in enumerate(v):
        run = 0 if on else run + 1
        if run == gap:
            cuts.append(i - gap // 2)
    bounds = [0] + [c for c in cuts if 0 < c < len(e)] + [len(e)]
    pieces = [(a, b) for a, b in zip(bounds, bounds[1:]) if v[a:b].sum() > 0]
    if len(pieces) < 2:
        return whole
    groups, ref = [[pieces[0]]], None
    for a, b in pieces:
        emb = SPEAKER.embed(x[a * 160: b * 160 + 240]) if v[a:b].sum() * 0.01 >= PRINT_MIN_SECONDS else None
        if (a, b) == pieces[0]:
            ref = emb
            continue
        if emb is not None and ref is not None and float(ref @ emb) < SPEAKER_SAME_MIN:
            groups.append([(a, b)])
            ref = emb
            continue
        groups[-1].append((a, b))
        if ref is None:
            ref = emb
    if len(groups) < 2:
        return whole
    scale = rate / SR
    out = []
    for g in groups:
        out.append((int(g[0][0] * 160 * scale), int(min(len(x), g[-1][1] * 160 + 240) * scale)))
    out[0] = (0, out[0][1])
    out[-1] = (out[-1][0], whole[0][1])
    return out


class EvaOutput:
    """What she played, on the phrases' clock, so a phrase can be checked against it."""

    def __init__(self, keep=120.0):
        self.parts = collections.deque()
        self.keep = keep
        self.lock = threading.Lock()

    def played(self, t0, pcm, rate, text=""):
        x = to16k(pcm, rate)
        with self.lock:
            self.parts.append((t0, t0 + len(x) / SR, x, text))
            while self.parts and self.parts[0][1] < t0 - self.keep:
                self.parts.popleft()

    def stopped(self, now):
        """She was cut off at `now`: what was still to come was never heard."""
        with self.lock:
            self.parts = collections.deque(
                (a, min(b, now), x[: max(0, int((now - a) * SR))], t) for a, b, x, t in self.parts if a < now)

    def loudest(self, t0, t1):
        """The loudest 20 ms of her own output between t0 and t1 (0 when silent, or when her sound is unknown)."""
        x = self.signal(t0, t1)
        n = len(x) // 320
        if not n:
            return 0.0
        return float(np.sqrt((x[: n * 320].reshape(n, 320) ** 2).mean(axis=1).max()))

    def lines(self, before):
        with self.lock:
            return [(a, b, t) for a, b, _x, t in self.parts if a <= before and t]

    def speaking(self, t0, t1):
        with self.lock:
            return any(a < t1 and b > t0 for a, b, _x, _t in self.parts)

    def last_end(self, before):
        ends = [b for a, b, _t in self.lines(before)]
        return max(ends) if ends else None

    def signal(self, t0, t1):
        """Her output between t0 and t1 (zeros where she was silent)."""
        n = max(0, int((t1 - t0) * SR))
        out = np.zeros(n, np.float32)
        with self.lock:
            for a, b, x, _t in self.parts:
                if b <= t0 or a >= t1:
                    continue
                s = int(round((a - t0) * SR))
                lo, hi = max(0, s), min(n, s + len(x))
                if hi > lo:
                    out[lo:hi] += x[lo - s: hi - s]
        return out

    def explains(self, t0, t1, pcm, rate, with_excess=False):
        """How well her output explains a phrase: the best correlation of the two loudness envelopes over
        the lags sound takes to come back (0..ECHO_LAG s), the share of the phrase's voiced time she was
        speaking, and (with_excess) the seconds of voiced sound far louder than her output there predicts --
        someone speaking over her. (0, 0[, 0]) when she was silent."""
        none = (0.0, 0.0, 0.0) if with_excess else (0.0, 0.0)
        if not self.speaking(t0 - ECHO_LAG, t1):
            return none
        mic = to16k(pcm, rate)
        _p, em = spectrum(mic)
        ref = self.signal(t0 - ECHO_LAG, t1)
        _q, er = spectrum(ref)
        if not len(em) or not len(er):
            return none
        vm = voiced(em)
        lm = np.log(em + 1.0)
        lr = np.log(er + 1.0)
        lag_frames = int(ECHO_LAG * 100)
        best, cover, excess = 0.0, 0.0, 0.0
        for lag in range(0, lag_frames + 1, 2):
            start = lag_frames - lag
            r = lr[start: start + len(lm)]
            if len(r) < len(lm) * 0.8:
                continue
            m = lm[: len(r)]
            mask = vm[: len(r)]
            if mask.sum() < 10:
                continue
            a, b = m[mask] - m[mask].mean(), r[mask] - r[mask].mean()
            c = float((a @ b) / (np.sqrt((a @ a) * (b @ b)) + 1e-9))
            if c > best:
                best = c
                ra = er[start: start + len(r)]
                on = ra > max(1.0, np.percentile(er, 50) * 0.5)
                cover = float((ra[mask] > max(1.0, np.percentile(er, 50) * 0.5)).mean())
                ma = em[: len(r)]
                both = mask & on
                gain = float(np.median(ma[both] / (ra[both] + 1e-9))) if both.sum() >= 5 else 0.0
                excess = float((mask & (ma > 3.0 * gain * ra + 1.0)).sum() * 0.01) if gain else 0.0
        return (best, cover, excess) if with_excess else (best, cover)


ECHO_CORR = 0.55
ECHO_COVER = 0.75


# ---- the ear -------------------------------------------------------------------------------------------------
@dataclass
class Phrase:
    t0: float
    t1: float
    pcm: bytes
    rate: int
    text: str
    arrived: float
    continues: bool = False       # cut at the phrase limit: the next piece is the same turn
    meta: dict = field(default_factory=dict)


@dataclass
class Turn:
    text: str
    speaker: str
    addressed: bool
    why: str
    phrases: list
    overheard: list = field(default_factory=list)
    spk_why: str = ""


# Nobody says this to an empty room. 2026-12-22 12:36: "are you able to hear me", "are you able to hear me clearly",
# "can you hear me please respond" -- each was understood word for word and put aside as a stranger's.
_CALLING = re.compile(r"\b(?:can|could|do|did|are) you (?:able to |even )?(?:hear(?:ing)?|listen(?:ing)?)\b(?: to)?(?: me)?\b|"
                      r"\bare you (?:still )?(?:there|awake|alive|working)\b|\bplease (?:respond|answer|reply)\b", re.I)


class Ear:
    def __init__(self, *, is_stop=None, unfinished=None, join=None):
        from core import runtime as _rt
        self.is_stop = is_stop or _rt.is_stop_phrase
        self.unfinished = unfinished or _rt.unfinished
        self.join = join or _rt.join_phrases
        self.owner = OwnerVoice()
        self.eva = EvaOutput()
        self.heard_other = collections.deque(maxlen=50)      # times someone other than owner/Eva spoke
        self.overheard = collections.deque(maxlen=OVERHEARD_KEEP)
        self.held = None                                     # (Turn, end of its last phrase)
        self.starts = []                                     # phrases begun, not recognised yet
        self.lock = threading.RLock()
        self.log = []                                        # per phrase: (speaker, addressed, why)
        self.on_learnt = None
        self.busy = lambda: False                            # voice.py: whether she is doing something for them now
        self.last_to_her = None                              # when the owner last spoke to her

    # ---- learning ----
    def enrol(self, pcm, rate=SR):
        self.owner.learn(listen(pcm, rate))

    def played(self, t0, pcm, rate, text=""):
        self.eva.played(t0, pcm, rate, text)

    # ---- who ----
    def who(self, ph: Phrase, s: Sound):
        corr, cover = self.eva.explains(ph.t0, ph.t1, ph.pcm, ph.rate)
        if corr >= ECHO_CORR and cover >= ECHO_COVER:
            return "eva", f"her own output explains it (corr {corr:.2f}, cover {cover:.2f})"
        if self.eva.speaking(ph.t0 - ECHO_LAG, ph.t1) and self._her_words(ph):
            return "eva", "her own words, while she was speaking"
        same = self.owner.same_voice(s.embedding)
        lv = self.owner.level()
        if lv and s.level < lv * FAINT and not (same is not None and same >= SPEAKER_SURE):
            return "other", f"far fainter than the owner ({s.level:.0f} vs {lv:.0f})"
        if not self.owner.known:
            return "owner", "no voice learnt yet"
        if same is not None:
            if same < (SPEAKER_SAME_MIN if lv else SPEAKER_NEW_MIC_MIN):
                return "other", f"not the owner's voice ({same:.2f})"
            return "owner", f"the owner's voice ({same:.2f})"
        if s.voiced_seconds < PRINT_MIN_SECONDS:
            return "owner", "too short to tell the voice; near and wideband"
        like = self.owner.likeness(s)
        if like is not None and like < LIKENESS_MIN:
            return "other", f"not the owner's voice ({like:.2f})"
        return "owner", f"the owner's voice ({like if like is not None else 0:.2f})"

    def _her_words(self, ph):
        from core.speaker import matches_spoken
        lines = [t for a, b, t in self.eva.lines(ph.t1) if b >= ph.t0 - 3.0]
        return bool(ph.text.strip()) and matches_spoken(ph.text, lines[-6:])

    # ---- for her? ----
    def meant(self, ph: Phrase, speaker: str, text=None):
        text = ph.text if text is None else text
        if speaker == "eva":
            return False, "her own voice"
        if self.is_stop(text) and speaker == "owner":
            return True, "a stop"
        if says_name(text):
            return True, "says her name"
        if _CALLING.search(text) and not any(ph.t0 - COMPANY_SECONDS <= t < ph.t0 for t in self.heard_other):
            return True, "asks whether she hears"
        if speaker != "owner":
            return False, "someone else, not to her"
        end = self.eva.last_end(ph.t1)
        if end is not None and (self.eva.speaking(ph.t0, ph.t1) or 0 <= ph.t0 - end <= FOLLOW_UP_SECONDS):
            return True, "answers her"
        company = any(ph.t0 - COMPANY_SECONDS <= t <= ph.t0 for t in self.heard_other)
        n = len(words(strip_filler(text)))
        try:
            working = bool(self.busy())
        except Exception:
            working = False
        if working and n >= 2 and (not company or request_like(text)):
            return True, "said while she works for them"          # "I meant ...", "not that one": it is about the work
        with_her = self.last_to_her is not None and 0 <= ph.t0 - self.last_to_her <= WITH_HER_SECONDS
        if company and with_her and n >= 2 and request_like(text):
            return True, "a request, in the middle of talking with her"
        if company:
            return False, "someone else is in the conversation and she was not named"
        if not words(strip_filler(text)) and not re.search(r"\b(?:okay|ok|alright|right)\b", text, re.I):
            return False, "only filler"
        if request_like(text):
            return True, "a request or a question, and nobody else is here"
        if len(words(strip_filler(text))) <= 3 and not _SELF_ANY.search(text):
            return True, "a short reply, and nobody else is here"
        return False, "thinking aloud"

    # ---- turns ----
    def started(self, t0):
        """Capture says a phrase began at t0 (it is not recognised yet): a held turn waits for it."""
        with self.lock:
            self.starts.append(t0)

    def hear(self, ph: Phrase):
        """-> turns ready now (a held turn that this phrase does not continue comes first)."""
        with self.lock:
            self.starts = [t for t in self.starts if t > ph.t1 - 0.05]
            out = self.tick(ph.arrived, before=ph.t0)
            text = (ph.text or "").strip()
            s = listen(ph.pcm, ph.rate)
            speaker, why_spk = self.who(ph, s)
            if speaker == "eva" and text:
                rest = self._over_her(ph, text)
                if rest:
                    speaker, why_spk, text = "owner", "spoke over her (her own words taken out)", rest
            if speaker == "other" and len(words(strip_filler(text))) >= 2:
                # Words, not sounds: a creak or a far hum is nobody. 2026-12-22 15:42 and 15:43: such a sound, in which no
                # word was heard, made the owner "someone in a conversation", and two plain requests were ignored.
                self.heard_other.append(ph.t0)
            if not text:
                self.log.append((speaker, False, "no words"))
                return out
            addressed, why = self.meant(ph, speaker, text)
            if not addressed and speaker == "owner" and why == "thinking aloud":
                tail = request_tail(text)
                if tail:
                    addressed, why, text = True, "a request after a remark, and nobody else is here", tail
            held = self.held[0] if self.held else None
            if held and held.speaker == speaker and ph.t0 - self.held[1] <= JOIN_SECONDS:
                self.held = None
                held.text = self.join(held.text, text)
                held.phrases.append(ph)
                held.addressed = held.addressed or addressed
                turn = held
            else:
                if held:
                    out += self._release(held)
                    self.held = None
                turn = Turn(text, speaker, addressed, why, [ph], spk_why=why_spk)
            self.log.append((speaker, turn.addressed, f"{why}; {why_spk}"))
            if (ph.continues or (not _closed(turn.text) and (self.unfinished(turn.text) or unfinished_request(turn.text)))) \
                    and JOIN_SECONDS > 0:
                self.held = (turn, ph.t1)
                return out
            return out + self._release(turn)

    def tick(self, now, before=None):
        """Releases a held turn once its rest can no longer come: nothing started within JOIN_SECONDS of its
        end (a phrase still being heard or recognised is waited for, up to HOLD_MAX)."""
        with self.lock:
            if not self.held:
                return []
            end = self.held[1]
            if before is not None and before - end <= JOIN_SECONDS:
                return []                                   # the phrase being heard now may be the rest
            waiting = any(end < t <= end + JOIN_SECONDS and t <= now for t in self.starts)
            if (now >= end + JOIN_SECONDS and not waiting) or now >= end + HOLD_MAX:
                turn, self.held = self.held[0], None
                return self._release(turn)
            return []

    def flush(self):
        with self.lock:
            if self.held:
                turn, self.held = self.held[0], None
                return self._release(turn)
            return []

    def _over_her(self, ph, text):
        """Words in a phrase of her own voice that she did not say: the person speaking over her."""
        lines = [t for a, b, t in self.eva.lines(ph.t1) if b >= ph.t0 - 3.0]
        rest = minus_words(text, lines)
        if not rest or not words(rest):
            return ""
        _c, _v, excess = self.eva.explains(ph.t0, ph.t1, ph.pcm, ph.rate, with_excess=True)
        return rest if (excess >= OVER_HER_SECONDS or len(words(rest)) >= 2) else ""

    def _release(self, turn):
        if not turn.addressed:
            if turn.speaker != "eva":
                self.overheard.append((turn.speaker, turn.text))
            return [turn]                      # returned so callers can keep it as context; not a request
        if turn.speaker == "owner":
            self.last_to_her = turn.phrases[-1].t1
        turn.overheard = list(self.overheard)
        self.overheard.clear()
        if turn.speaker == "owner" and turn.spk_why != "no voice learnt yet":
            for ph in turn.phrases:
                snd = listen(ph.pcm, ph.rate)
                if snd.voiced_seconds >= LEARN_MIN_SECONDS:
                    self.owner.learn(snd)
            if self.on_learnt:
                self.on_learnt()
        elif turn.speaker == "owner" and not self.owner.known:
            snd = listen(turn.phrases[0].pcm, turn.phrases[0].rate)
            if snd.voiced_seconds >= LEARN_MIN_SECONDS:
                self.owner.learn(snd)                 # the first voice that asks her for something
        return [turn]


# ---- the harness's entry: one clip ---------------------------------------------------------------------------
_ENROLLED, _ENROLLED_LOCK = {}, threading.Lock()
def evaluate(phrases, texts, clip, delay=0.8):
    """For tools/audio_eval/harness.py: phrases on the clip's clock -> (per-phrase decisions, turn texts)."""
    import os
    import wave
    ear = Ear()
    set_dir = clip.get("set_dir")
    enrol = os.path.join(set_dir, "enroll", clip["owner"] + ".wav") if set_dir else None
    if enrol and os.path.exists(enrol):
        with _ENROLLED_LOCK:
            known = _ENROLLED.get(enrol)
        if known is None:
            with wave.open(enrol, "rb") as w:
                known = listen(w.readframes(w.getnframes()), w.getframerate())
            with _ENROLLED_LOCK:
                _ENROLLED[enrol] = known
        ear.owner.learn(known)
    if clip.get("eva_playback") and set_dir:
        with wave.open(os.path.join(set_dir, "clips", clip["id"] + ".eva.wav"), "rb") as w:
            play = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
        for e in clip["events"]:
            if e["spk"] == "eva":
                a, b = int(e["start"] * SR), int(e["end"] * SR)
                ear.played(e["start"], play[a:b], SR, e["text"])
    if clip.get("owner_level"):
        ear.owner.levels = [clip["owner_level"]]          # as learnt on this microphone (the baseline has it too)
    decided = [{"spk": "owner", "turn": None} for _ in phrases]
    turns, index = [], {}
    pending = []

    def take(ts):
        for t in ts:
            if not t.addressed:
                continue
            turns.append(t.text)
            for ph in t.phrases:
                decided[index[id(ph)]]["turn"] = len(turns) - 1

    registered = set()
    for i, (p, text) in enumerate(zip(phrases, texts)):
        ph = Phrase(p["start"], p["end"], p["pcm"], SR, text, p["emit"] + delay,
                    continues=bool((p.get("meta") or {}).get("continues")))
        for j, q in enumerate(phrases):                 # capture has seen these phrases begin by now
            if j not in registered and q["start"] <= ph.arrived:
                registered.add(j)
                ear.started(q["start"])
        index[id(ph)] = i
        pending.append(ph)
        n = len(ear.log)
        take(ear.hear(ph))
        if len(ear.log) > n:
            decided[i]["spk"] = ear.log[-1][0]
        else:
            decided[i]["spk"] = "owner"
    take(ear.flush())
    return decided, turns
