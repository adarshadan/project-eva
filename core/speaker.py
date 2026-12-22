"""Eva core -- her voice, on its own thread.

Before, speaking was a tool call: the worker that runs tasks sat blocked for
the whole playback (26 s for one passage in eva.log), so nothing else could
happen while she talked, and a stop had to wait for the tool to return.

Now the agent hands text to the Speaker and carries on. The Speaker:
  * shows the bubble and speaks, one utterance at a time, in order;
  * splits long text at sentence boundaries and synthesizes the next part
    while the current one plays, so she starts talking after the first
    sentence is ready instead of after the whole passage;
  * stops instantly on stop(), dropping anything queued;
  * gives up the floor when somebody talks over her (yield_floor): the sound stops at once, and what was
    said decides whether the line is dropped (stop) or picked up where it was (resume_floor);
  * owns the "ignore the mic while I am talking" window, which used to be
    scattered through main.py.
"""
import queue
import re
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import config
from logger import get_logger

log = get_logger(__name__)

CHUNK_MIN_CHARS = 160        # later parts are grouped so pauses are rare
_SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=[A-Z0-9\"'(])")


def split_for_speech(text: str) -> list:
    sentences = [s.strip() for s in _SENTENCE.split(" ".join(text.split())) if s.strip()]
    if not sentences:
        return []
    chunks, buf = [sentences[0]], ""
    for s in sentences[1:]:
        buf = f"{buf} {s}".strip()
        if len(buf) >= CHUNK_MIN_CHARS:
            chunks.append(buf)
            buf = ""
    if buf:
        chunks.append(buf)
    return chunks


# After she stops, the recogniser can still deliver a phrase it was hearing
# while she spoke -- but only for a moment. (20 s once swallowed a real request
# that happened to share "in West Bengal" with her previous answer.)
ECHO_WINDOW_SECONDS = 3.0
ECHO_COVERAGE = 0.6          # share of the heard words that must be her own run of words
_WORD = re.compile(r"[a-z0-9']+")


def _words(text):
    return _WORD.findall((text or "").lower())


def matches_spoken(heard: str, spoken: list, run: int = 3) -> bool:
    """Whether heard text is her own speech coming back (ideas from
    agenticSeek's echo filter, written for Eva). Most of the heard words must
    be covered by runs of `run`+ consecutive words she said -- one shared
    phrase ("in West Bengal") inside a new request is NOT an echo. Short
    phrases must consist entirely of her words."""
    h = _words(heard)
    if not h or not spoken:
        return False
    said_words = [w for t in spoken for w in _words(t)]
    said_text = " " + " ".join(said_words) + " "
    if len(h) >= run:
        covered = [False] * len(h)
        for i in range(len(h) - run + 1):
            if " " + " ".join(h[i:i + run]) + " " in said_text:
                for j in range(i, i + run):
                    covered[j] = True
        if sum(covered) / len(h) >= ECHO_COVERAGE:
            return True
    vocab = set(said_words)
    if len(h) >= 2 and sum(w in vocab for w in h) == len(h):
        return True
    # Fuzzy match: recognisers often drop or slightly alter words from speaker bleed
    h_str = " ".join(h)
    import difflib
    for sp in spoken:
        sp_words = _words(sp)
        if not sp_words:
            continue
        sp_str = " ".join(sp_words)
        if h_str in sp_str or (len(sp_words) >= 3 and sp_str in h_str):
            return True
        if difflib.SequenceMatcher(None, h_str, sp_str).ratio() >= 0.70:
            return True
    # Overlap check: if >= 75% of heard words are in what she just said
    if len(h) >= 2 and sum(w in vocab for w in h) / len(h) >= 0.75:
        return True
    return False


RESUME_BACK_SECONDS = 0.7        # picking a line up again, she goes back about two words
HOLD_QUIET_SECONDS = 5.0         # nobody has spoken for this long after she gave way: she carries on
HOLD_MAX_SECONDS = 40.0


def _length(path):
    """Seconds of sound in a .wav; None for anything else (the backup voice's .mp3)."""
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return None


def _cut_front(path, seconds):
    """Drops the first `seconds` of a .wav in place."""
    with wave.open(path, "rb") as w:
        params = w.getparams()
        w.setpos(min(params.nframes, max(0, int(seconds * params.framerate))))
        rest = w.readframes(params.nframes)
    with wave.open(path, "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(params.sampwidth)
        w.setframerate(params.framerate)
        w.writeframes(rest)


def reading_ms(text: str) -> int:
    return max(4000, min(15000, len(text) * 70))


class Speaker:
    def __init__(self, voice_module, show_bubble, set_status, *, on_error=None,
                 pause_mic=None, resume_mic=None):
        self._voice = voice_module
        self._show_bubble = show_bubble        # (text, duration_ms) -> None, thread-safe
        self._set_status = set_status          # (text or None) -> None; None = back to idle
        self._on_error = on_error
        self._pause_mic, self._resume_mic = pause_mic, resume_mic
        self._q = queue.Queue()
        self._gen = 0
        self._lock = threading.Lock()
        self._ignore_until = 0.0
        self._pending = 0                      # utterances queued or playing
        self._recent = []                      # (time, text) she said, for the echo filter
        self._synth = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts-synth")
        self._hold = None                      # {"verdict": Event, "carry_on": bool} while somebody else has the floor
        self._line = None                      # (text, characters of it already heard) of the line being said
        self.person_speaking = lambda: False   # eva_app/conversation.py: voice.person_speaking
        threading.Thread(target=self._loop, name="speaker", daemon=True).start()

    # ---- public ------------------------------------------------------------------
    def say(self, text: str, *, speak: bool = True, bubble: bool = True, show: str = None):
        """Say `text`; the bubble shows `show` (the whole of a long reply) or
        the same text."""
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            gen = self._gen
            self._pending += 1
        # Made ready at once, in the order the lines were given: when one is already being said there is no
        # gap before this one.
        ready = None
        if speak:
            chunks = split_for_speech(text)
            if chunks:
                ready = self._synth.submit(self._voice.synthesize, chunks[0])
        self._q.put((gen, text, speak, bubble, (show or "").strip() or text, ready))

    # ---- somebody is talking over her -----------------------------------------------------
    def holding(self) -> bool:
        return self._hold is not None

    def yield_floor(self) -> bool:
        """She stops in the middle of the line and waits to hear what it is. True if she was talking."""
        with self._lock:
            if self._pending <= 0 or (self._hold is not None and not self._hold["verdict"].is_set()):
                return False
            self._hold = {"verdict": threading.Event(), "carry_on": False}
        self._voice.stop_speaking()
        return True

    def resume_floor(self):
        """It was nothing for her: she picks the line up again."""
        with self._lock:
            hold = self._hold
        if hold is not None:
            hold["carry_on"] = True
            hold["verdict"].set()

    def heard_so_far(self):
        """What the person has heard of the line she is in the middle of; None when she is not in one."""
        line = self._line
        if line is None:
            return None
        text, n = line
        return text[:n].rsplit(" ", 1)[0].strip() if n < len(text) else text

    def asking(self) -> bool:
        """The line she is saying ends in a question: a "yes" now is an answer."""
        line = self._line
        return bool(line) and line[0].rstrip().endswith("?")

    def _wait_for_floor(self, gen) -> bool:
        """Blocks while somebody else has the floor. True: carry on with the line."""
        with self._lock:
            hold = self._hold
        if hold is None:
            return self._current(gen)
        self._set_status(None)
        began = quiet_since = time.monotonic()
        while not hold["verdict"].wait(0.1):
            now = time.monotonic()
            try:
                if self.person_speaking():
                    quiet_since = now
            except Exception:
                pass
            if now - quiet_since >= HOLD_QUIET_SECONDS or now - began >= HOLD_MAX_SECONDS:
                hold["carry_on"] = True
                break
        with self._lock:
            if self._hold is hold:
                self._hold = None
        if hold["carry_on"] and self._current(gen):
            self._set_status("Speaking")
            return True
        return False

    def stop(self) -> bool:
        """Cuts off speech and drops everything queued. True if she was talking."""
        with self._lock:
            self._gen += 1
            hold, self._hold = self._hold, None
        if hold is not None:
            hold["carry_on"] = False
            hold["verdict"].set()
        dropped = 0
        while True:
            try:
                self._drop_ready(self._q.get_nowait()[5])
                dropped += 1
            except queue.Empty:
                break
        with self._lock:
            self._pending -= dropped
        interrupted = self._voice.stop_speaking()
        self._ignore_until = 0.0
        return bool(interrupted or dropped or hold is not None)

    def _drop_ready(self, future):
        """A line made ready and then not said: its sound file is thrown away."""
        if future is not None and not future.cancel():
            future.add_done_callback(lambda f: not f.cancelled() and f.exception() is None
                                     and self._voice.discard(f.result()))

    def is_echo(self, heard: str) -> bool:
        """True if the microphone is hearing her own recent words."""
        now = time.time()
        talking = self.busy()                  # takes the lock itself; never call it holding the lock
        with self._lock:
            self._recent = [(t, x) for t, x in self._recent if now - t < 120]
            recent = [x for t, x in self._recent]
        window = talking or now < self._ignore_until + ECHO_WINDOW_SECONDS
        return window and matches_spoken(heard, recent[-6:])

    def ignoring_mic(self) -> bool:
        """True while her own voice may still be reaching the microphone."""
        return time.time() < self._ignore_until

    def busy(self) -> bool:
        with self._lock:
            return self._pending > 0

    def wait_idle(self, timeout: float = 10.0) -> bool:
        end = time.time() + timeout
        while self.busy() and time.time() < end:
            time.sleep(0.05)
        return not self.busy()

    def shutdown(self):
        self.stop()
        self._synth.shutdown(wait=False, cancel_futures=True)

    # ---- the voice thread ----------------------------------------------------------
    def _current(self, gen) -> bool:
        with self._lock:
            return gen == self._gen

    def _loop(self):
        while True:
            gen, text, speak, bubble, shown, ready = self._q.get()
            try:
                if self._wait_for_floor(gen):
                    if bubble:
                        self._show_bubble(shown, reading_ms(shown))
                    if speak:
                        ready, first = None, ready
                        self._speak(gen, text, first)
            except Exception:
                log.exception("Speaker failed on an utterance -- continuing")
            finally:
                self._drop_ready(ready)
                self._line = None
                with self._lock:
                    self._pending -= 1
                    idle = self._pending <= 0
                if idle:
                    self._set_status(None)

    def _play(self, gen, path, text, before, chunk):
        """Plays one part, giving way and picking up again as often as it takes. True when it was all said."""
        total, base = _length(path), 0.0          # base: seconds already cut off the front of the file

        def heard_to(seconds):
            n = min(len(text), before + int(len(chunk) * min(1.0, seconds / total))) if total else before
            was = self._line[1] if self._line and self._line[0] == text else 0
            self._line = (text, max(n, was))
        while True:
            if not self._wait_for_floor(gen):
                return False
            heard_to(0.0)
            started = time.monotonic()
            if not self._voice.play_file(path):
                self._line = (text, min(len(text), before + len(chunk)))
                return True
            heard = max(0.0, time.monotonic() - started - 0.1)
            heard_to(base + heard)
            if not self.holding():
                return False                              # a stop, not a pause
            if total and heard > RESUME_BACK_SECONDS:     # else this part is said again from where it began
                skip = heard - RESUME_BACK_SECONDS
                try:
                    _cut_front(path, skip)
                    base += skip
                except Exception:
                    log.exception("Could not pick the line up in the middle -- saying this part again")

    def _speak(self, gen, text, ready=None):
        chunks = split_for_speech(text)
        if not chunks:
            return
        before = 0
        self._line = (text, 0)
        with self._lock:
            self._recent.append((time.time(), text))
        paused = False
        if config.PAUSE_MIC_WHILE_SPEAKING and self._pause_mic:
            paused = bool(self._pause_mic())
        self._set_status("Speaking")
        # Generous estimate in case playback fails before it finishes.
        self._ignore_until = time.time() + 1.5 + len(text) * 0.075
        pending = ready or self._synth.submit(self._voice.synthesize, chunks[0])
        try:
            for i in range(len(chunks)):
                try:
                    path = pending.result(timeout=75)
                except Exception as e:
                    log.error(f"Speech synthesis failed: {e}")
                    if self._on_error:
                        self._on_error(str(e))
                    pending = None
                    return
                pending = (self._synth.submit(self._voice.synthesize, chunks[i + 1])
                           if i + 1 < len(chunks) and self._current(gen) else None)
                try:
                    if not self._current(gen):
                        return
                    note = getattr(self._voice, "set_saying", None)
                    if note:
                        note(chunks[i])                  # her ear knows the words she is about to say
                    if not self._play(gen, path, text, before, chunks[i]):
                        return                            # interrupted
                    before += len(chunks[i]) + 1
                except Exception as e:
                    log.error(f"Playback failed: {e}")
                    if self._on_error:
                        self._on_error(str(e))
                    return
                finally:
                    self._voice.discard(path)
        finally:
            if pending is not None:                       # a part synthesized but never played
                pending.add_done_callback(lambda f: f.exception() is None and self._voice.discard(f.result()))
            self._ignore_until = time.time() + config.MIC_IGNORE_TAIL_SECONDS
            if paused and self._resume_mic:
                self._resume_mic()
