"""Scores Eva's whole hearing path on the labelled test set, offline. Nothing is played: each clip is fed into her
real capture code (voice._ContinuousListener) through a stream that reads the file -- the software channel
the microphone normally fills -- then recognised, then passed through what decides which turns reach her brain.

    python tools/audio_eval/harness.py --set D:/eva-avatar/audio-testset --pipeline baseline --asr oracle
    python tools/audio_eval/harness.py ... --pipeline current --asr nvidia:parakeet-tdt-0.6b-v2

--asr oracle: the true words fully inside each phrase (fast, isolates capture and turn logic from recognition);
any other value runs a real recogniser on every phrase (cached by the phrase's audio, so reruns are cheap).

Metrics (per clip kind and overall):
  cut_words     words of the person's lines that a phrase boundary cut through or left out, of lines heard
  wer           word error rate of what reached her brain, against every line meant for her (a missed line = all
                words wrong)
  speaker       share of phrases whose speaker (owner / eva / other) was named right
  addressed     share of phrases rightly judged meant for Eva or not; with precision, recall, false triggers
  turns_ok      share of clips where exactly the lines meant for her reached her brain, once each, readable
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import queue
import re
import sys
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("EVA_CODE") or os.path.dirname(os.path.dirname(HERE))   # whose code is scored
sys.path.insert(0, ROOT)
os.environ.setdefault("EVA_LOG_PATH", os.path.join(HERE, "harness.log"))

import config          # noqa: E402
import voice           # noqa: E402
import speech_recognition as sr   # noqa: E402

R = 16000
CHUNK = 1024


# ---- the software microphone ---------------------------------------------------------------------------------
class FileStream:
    """What sr.Microphone's stream gives voice.py (read(chunk) -> bytes), filled from a clip instead of a device.
    `pos` is how many samples have been read, so a phrase can be placed on the clip's own clock."""

    def __init__(self, pcm: bytes, on_end):
        self.pcm, self.i, self.on_end = pcm, 0, on_end

    @property
    def pos(self):
        return self.i // 2

    def read(self, n, exception_on_overflow=False):
        b = self.pcm[self.i: self.i + n * 2]
        self.i += n * 2
        if len(b) < n * 2:
            self.on_end()
            return b"\x00" * (n * 2)          # silence after the clip lets a last phrase finish
        return b


class FileSource(sr.AudioSource):
    SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = R, 2, CHUNK

    def __init__(self, stream):
        self.stream = stream

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _LearntLevel:
    """Stands in for a VoiceLevel that has already learnt the person's loudness (as after a day of use)."""

    def __init__(self, level):
        self.v = level

    def level(self):
        return self.v

    def faint(self):
        pass

    def understood(self, level):
        pass


def capture(pcm: bytes, owner_level=None, tail_seconds=4.0):
    """Feeds one clip through voice._ContinuousListener's capture loop. -> phrases:
    [{"start","end" (s on the clip), "emit" (s when the phrase was handed on), "pcm", "meta"}]"""
    out = []
    listener = voice._ContinuousListener(sr.Recognizer(), None, None, phrase_time_limit=config.STT_PHRASE_TIME_LIMIT)
    extra = {"left": int(tail_seconds * R / CHUNK)}

    def ended():
        extra["left"] -= 1
        if extra["left"] <= 0:
            listener.running.clear()
    stream = FileStream(pcm + b"", ended)
    src = FileSource(stream)
    # calibration, as start_always_listening does: the first second of the room
    room, gate = voice.calibrate(src)
    listener.r.energy_threshold = gate
    stream.i = 0
    q = listener.q

    class _Q:
        def put(self, item):
            if item is None:
                return
            audio = item[0]
            raw = audio.get_raw_data()
            at = pcm.find(raw[: CHUNK * 4])
            start = at / 2 / R if at >= 0 else max(0.0, stream.pos / R - len(raw) / 2 / R)
            out.append({"start": round(start, 3), "end": round(start + len(raw) / 2 / R, 3),
                        "emit": round(stream.pos / R, 3), "pcm": raw, "meta": getattr(audio, "eva_meta", {})})
    listener.q = _Q()
    saved_vl = voice._voice_level["vl"]
    voice._voice_level["vl"] = _LearntLevel(owner_level) if owner_level else None
    saved_hooks = list(voice._capture_state["hooks"])
    voice._capture_state["hooks"].clear()
    try:
        listener.running.set()
        listener._capture_stream(src, stream)
    finally:
        voice._voice_level["vl"] = saved_vl
        voice._capture_state["hooks"][:] = saved_hooks
        listener.q = q
    return out


# ---- recognisers ---------------------------------------------------------------------------------------------
class OracleASR:
    name = "oracle"

    def __call__(self, phrase, events):
        """The true words fully inside the phrase, in time order, with a sentence break where one line ends
        and another begins (a real recogniser punctuates)."""
        a, b = phrase["start"] - 0.03, phrase["end"] + 0.03
        ws = sorted((s, k, w) for k, ev in enumerate(events) for w, s, e in ev["words"] if s >= a and e <= b)
        out, last = [], None
        for _s, k, w in ws:
            if last is not None and k != last and out:
                out[-1] = out[-1].rstrip(",.?!") + "."
            out.append(w)
            last = k
        return " ".join(out)


class CachedASR:
    def __init__(self, engine, folder):
        self.name, self.lock = engine, threading.Lock()
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, re.sub(r"[^\w.-]+", "_", engine) + ".jsonl")
        self.cache = {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                        self.cache[d["k"]] = d["t"]
                    except Exception:
                        pass

    def __call__(self, phrase, events):
        k = hashlib.sha1(phrase["pcm"]).hexdigest()
        if k in self.cache:
            return self.cache[k]
        text = self.recognise(phrase["pcm"])
        with self.lock:
            self.cache[k] = text
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": k, "t": text}) + "\n")
        return text

    def recognise(self, pcm):
        eng = self.name
        for attempt in range(5):
            try:
                if eng == "google":
                    try:
                        return sr.Recognizer().recognize_google(sr.AudioData(pcm, R, 2))
                    except sr.UnknownValueError:
                        return ""
                if eng.startswith("nvidia:"):
                    import stt_nvidia
                    return stt_nvidia._recognise(eng.split(":", 1)[1], pcm, time.monotonic)
                if eng == "eva":                        # whatever voice.recognize does now, fallbacks included
                    try:
                        return voice.recognize(sr.Recognizer(), sr.AudioData(pcm, R, 2))
                    except sr.UnknownValueError:
                        return ""
                raise ValueError(eng)
            except (sr.RequestError, OSError, RuntimeError) as e:
                time.sleep(2 * (attempt + 1))
                err = e
            except Exception as e:                      # gRPC errors etc.
                time.sleep(2 * (attempt + 1))
                err = e
        raise RuntimeError(f"{eng} failed: {err}")


# ---- what reaches her brain ----------------------------------------------------------------------------------
_CAPTURE_LOCK = threading.Lock()
ASR_DELAY = 0.8          # seconds between a phrase being handed on and its words arriving


def eva_lines(events):
    return [e for e in events if e["spk"] == "eva"]


def baseline_turns(phrases, events, texts):
    """The runtime as it was (core/runtime.Runtime.heard + Speaker's echo filter), on the clip's clock.
    -> per phrase {"spk","addressed","delivered_as": turn index or None}; turns: [text]"""
    from core.runtime import is_stop_phrase, unfinished, join_phrases
    from core.speaker import matches_spoken, ECHO_WINDOW_SECONDS
    evas = eva_lines(events)
    turns, decided, held = [], [], None

    def ignore_until(t):
        u = 0.0
        for e in evas:
            if e["start"] <= t:
                u = e["start"] + 1.5 + len(e["text"]) * 0.075
                if e["end"] <= t:
                    u = e["end"] + config.MIC_IGNORE_TAIL_SECONDS
        return u
    for i, (ph, text) in enumerate(zip(phrases, texts)):
        t = ph["emit"] + ASR_DELAY
        d = {"spk": "owner", "addressed": False, "turn": None}
        decided.append(d)
        if held and t > held[1]:
            turns.append(held[0])
            for j in held[2]:
                decided[j]["turn"] = len(turns) - 1
            held = None
        if not text.strip():
            continue
        if is_stop_phrase(text):
            d.update(addressed=True)
            turns.append(text)
            d["turn"] = len(turns) - 1
            continue
        talking = any(e["start"] <= t <= e["end"] for e in evas)
        iu = ignore_until(t)
        spoken = [e["text"] for e in evas if e["start"] <= t]
        if (talking or t < iu + ECHO_WINDOW_SECONDS) and matches_spoken(text, spoken[-6:]):
            d["spk"] = "eva"
            continue
        if t < iu and not (config.BARGE_IN and len(text.split()) >= 3):
            continue
        d["addressed"] = True
        if held:
            text, idx = join_phrases(held[0], text), held[2] + [i]
            held = None
            turns.append(text)
            for j in idx:
                decided[j]["turn"] = len(turns) - 1
            continue
        if unfinished(text) and float(getattr(config, "STT_JOIN_UNFINISHED_SECONDS", 3.0) or 0) > 0:
            held = (text, t + float(config.STT_JOIN_UNFINISHED_SECONDS), [i])
            continue
        turns.append(text)
        d["turn"] = len(turns) - 1
    if held:
        turns.append(held[0])
        for j in held[2]:
            decided[j]["turn"] = len(turns) - 1
    return decided, turns


def split_pieces(phrases):
    """The current pipeline splits a phrase where the voice changes, before recognition (as voice.py does)."""
    from core import hearing_turns
    out = []
    for ph in phrases:
        cuts = hearing_turns.split_speakers(ph["pcm"], R)
        if len(cuts) == 1:
            out.append(ph)
            continue
        for k, (a, b) in enumerate(cuts):
            meta = dict(ph["meta"])
            if k < len(cuts) - 1:
                meta.pop("continues", None)
            out.append({"start": round(ph["start"] + a / R, 3), "end": round(ph["start"] + b / R, 3),
                        "emit": ph["emit"], "pcm": ph["pcm"][a * 2: b * 2], "meta": meta})
    return out


def current_turns(phrases, events, texts, clip):
    """The runtime as it is now: hearing.Ear decides speaker, addressee and turn joining."""
    from core import hearing_turns
    return hearing_turns.evaluate(phrases, texts, clip)


# ---- scoring -------------------------------------------------------------------------------------------------
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
        "seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _num(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + _num(n % 100))
    if n < 1000000:
        return _num(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + _num(n % 1000))
    return str(n)


SAME = {"minimize": "minimise", "ok": "okay", "alright": "all right", "x": "times", "percent": "per cent",
        "eve": "eva", "ava": "eva", "iva": "eva", "evo": "eva"}


def norm(text):
    t = str(text or "").lower().replace("%", " percent").replace("&", " and ")
    t = re.sub(r"(\d),(\d)", r"\1\2", t)
    t = re.sub(r"\d+", lambda m: " " + _num(int(m.group())) + " ", t)
    t = re.sub(r"[^a-z' ]+", " ", t).replace("'", "")
    out = []
    for w in t.split():
        out.extend(SAME.get(w, w).split())
    return out


def edits(ref, hyp):
    d = list(range(len(hyp) + 1))
    for i in range(1, len(ref) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(hyp) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (ref[i - 1] != hyp[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(hyp)]


def full_text(ev):
    return ev["text"] + (" " + ev["part2"] if ev.get("part2") else "")


def overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def score_clip(clip, phrases, decided, turns):
    ev = clip["events"]
    res = collections.Counter()
    # which event each phrase mostly holds
    dom = []
    for ph in phrases:
        best, bo = None, 0.0
        for k, e in enumerate(ev):
            o = sum(overlap(ph["start"], ph["end"], s, en) for _, s, en in e["words"])
            if o > bo:
                best, bo = k, o
        dom.append(best)
    # cut words: the owner's lines that were heard at all
    for k, e in enumerate(ev):
        if e["spk"] != "owner":
            continue
        ws = e["words"]
        inside = [any(ph["start"] - 0.03 <= s and en <= ph["end"] + 0.03 for ph in phrases) for _, s, en in ws]
        if not any(inside):
            res["owner_lines_missed"] += 1
            continue
        res["owner_words"] += len(ws)
        res["cut_words"] += len(ws) - sum(inside)
        res["cut_first"] += 0 if inside[0] else 1
        res["cut_last"] += 0 if inside[-1] else 1
        res["owner_lines_heard"] += 1
    # speaker and addressee, per phrase that holds speech
    for ph, d, k in zip(phrases, decided, dom):
        # the voices in this phrase: every line holding at least 30% of its speech (a phrase can hold two)
        held = collections.Counter()
        for kk, e in enumerate(ev):
            held[kk] = sum(overlap(ph["start"], ph["end"], s, en) for _, s, en in e["words"])
        total = sum(held.values())
        present = [kk for kk, v in held.items() if total and v >= 0.3 * total] or ([k] if k is not None else [])
        cls = lambda spk: "other" if spk in ("guest", "call") else spk      # noqa: E731
        res["phrases"] += 1
        if present:
            res["spk_n"] += 1
            res["spk_ok"] += d["spk"] in {cls(ev[kk]["spk"]) for kk in present}
        pred = d["turn"] is not None
        truths = {bool(ev[kk]["addressed"]) for kk in present} or {False}
        truth_addr = pred if pred in truths else (True in truths)
        res["addr_ok"] += pred == truth_addr
        res["addr_tp"] += pred and truth_addr
        res["addr_fp"] += pred and not truth_addr
        res["addr_fn"] += (not pred) and truth_addr
    # turns: which event each delivered turn belongs to
    turn_ev = {}
    for ph, d, k in zip(phrases, decided, dom):
        if d["turn"] is not None:
            c = turn_ev.setdefault(d["turn"], collections.Counter())
            for kk, e in enumerate(ev):                  # every line this phrase overlaps is a candidate
                o = overlap(ph["start"], ph["end"], e["start"], e["end"])
                if o > 0:
                    c[kk] += o
            if k is None:
                c[None] += 0
    owner_of = {}
    for t, c in turn_ev.items():
        hyp = set(norm(turns[t]))
        cands = [k for k in c if k is not None]
        if not cands:
            owner_of[t] = None
            continue
        # the line whose words the turn shares most; time overlap breaks ties (a phrase can hold two voices)
        owner_of[t] = max(cands, key=lambda k: (len(hyp & set(norm(full_text(ev[k])))) /
                                                max(1, len(set(norm(full_text(ev[k]))))), c[k]))
    ok = True
    for k, e in enumerate(ev):
        if not e["addressed"]:
            continue
        ref = norm(full_text(e))
        ts = [t for t, kk in owner_of.items() if kk == k]
        hyp = norm(" ".join(turns[t] for t in sorted(ts)))
        n_err = edits(ref, hyp) if ts else len(ref)
        res["wer_words"] += len(ref)
        res["wer_err"] += min(n_err, max(len(ref), len(hyp)))
        res["addr_lines"] += 1
        if len(ts) == 0:
            res["turn_missed"] += 1
            ok = False
        elif len(ts) > 1:
            res["turn_split"] += 1
            ok = False
        elif n_err > max(1, 0.25 * len(ref)):
            res["turn_garbled"] += 1
            ok = False
        else:
            res["turn_good"] += 1
    for t, k in owner_of.items():
        if k is None or not ev[k]["addressed"]:
            res["turn_wrong"] += 1
            ok = False
    res["clips"] += 1
    res["clips_ok"] += ok
    return res, ok


def summary(c):
    f = lambda a, b: round(a / b, 4) if b else None   # noqa: E731
    return {"clips": c["clips"], "turns_ok": f(c["clips_ok"], c["clips"]),
            "cut_words": f(c["cut_words"], c["owner_words"]), "cut_first": f(c["cut_first"], c["owner_lines_heard"]),
            "cut_last": f(c["cut_last"], c["owner_lines_heard"]),
            "owner_lines_missed": c["owner_lines_missed"],
            "wer": f(c["wer_err"], c["wer_words"]), "speaker": f(c["spk_ok"], c["spk_n"]),
            "addressed": f(c["addr_ok"], c["phrases"]),
            "addr_precision": f(c["addr_tp"], c["addr_tp"] + c["addr_fp"]),
            "addr_recall": f(c["addr_tp"], c["addr_tp"] + c["addr_fn"]),
            "wrong_turns": c["turn_wrong"], "missed": c["turn_missed"], "split": c["turn_split"],
            "garbled": c["turn_garbled"], "good": c["turn_good"], "addressed_lines": c["addr_lines"]}


def load(set_dir, only=None, limit=None):
    clips = []
    with open(os.path.join(set_dir, "manifest.jsonl"), encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            if only and not re.search(only, c["id"]):
                continue
            clips.append(c)
    return clips[:limit] if limit else clips


def read_pcm(path):
    with wave.open(path, "rb") as w:
        return w.readframes(w.getnframes())


def owner_level(clip, pcm):
    import numpy as np
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    lv = []
    for e in clip["events"]:
        if e["spk"] == "owner":
            seg = x[int(e["start"] * R): int(e["end"] * R)]
            if len(seg) > 1024:
                fr = seg[: len(seg) // 1024 * 1024].reshape(-1, 1024)
                lv.append(float(np.percentile(np.sqrt((fr ** 2).mean(axis=1)), 90)))
    return float(np.median(lv)) if lv else None


def run_one(clip, set_dir, pipeline, asr):
    pcm = read_pcm(os.path.join(set_dir, "clips", clip["id"] + ".wav"))
    with _CAPTURE_LOCK:                     # capture swaps voice.py's learnt level: one clip at a time
        phrases = capture(pcm, owner_level(clip, pcm))
    if pipeline != "baseline":
        phrases = split_pieces(phrases)
    texts = [asr(ph, clip["events"]) for ph in phrases]
    clip = dict(clip, owner_level=owner_level(clip, pcm))
    if pipeline == "baseline":
        decided, turns = baseline_turns(phrases, clip["events"], texts)
    else:
        clip = dict(clip, set_dir=set_dir)
        decided, turns = current_turns(phrases, clip["events"], texts, clip)
    res, ok = score_clip(clip, phrases, decided, turns)
    detail = {"id": clip["id"], "ok": ok, "turns": turns,
              "phrases": [{"s": p["start"], "e": p["end"], "text": t, "spk": d["spk"], "turn": d["turn"]}
                          for p, t, d in zip(phrases, texts, decided)]}
    return res, detail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="D:/eva-avatar/audio-testset")
    ap.add_argument("--pipeline", default="current", choices=["baseline", "current"])
    ap.add_argument("--asr", default="oracle")
    ap.add_argument("--only")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out")
    args = ap.parse_args()
    clips = load(args.set, args.only, args.limit)
    asr = OracleASR() if args.asr == "oracle" else CachedASR(args.asr, os.path.join(args.set, "asr-cache"))
    total, kinds, details = collections.Counter(), collections.defaultdict(collections.Counter), []
    t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        for n, (res, det) in enumerate(pool.map(lambda c: run_one(c, args.set, args.pipeline, asr), clips), 1):
            if n % 200 == 0:
                print(f"  {n}/{len(clips)} clips, {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
            total.update(res)
            kinds[det["id"].rsplit("-", 1)[0]].update(res)
            details.append(det)
    report = {"pipeline": args.pipeline, "asr": args.asr, "seconds": round(time.time() - t0, 1),
              "overall": summary(total), "by_kind": {k: summary(v) for k, v in sorted(kinds.items())}}
    tag = re.sub(r"[^\w.-]+", "_", args.asr)
    out = args.out or os.path.join(args.set, "results", f"{args.pipeline}-{tag}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(dict(report, details=details), f, indent=1)
    print(json.dumps(report["overall"]))
    for k, v in report["by_kind"].items():
        print(f"{k:10s} ok={v['turns_ok']} cut={v['cut_words']} wer={v['wer']} spk={v['speaker']} "
              f"addr={v['addressed']} wrong={v['wrong_turns']} miss={v['missed']} split={v['split']} garb={v['garbled']}")


if __name__ == "__main__":
    main()
