"""Builds the labelled hearing test set: clips of what Eva's microphone would pick up, made offline into WAV files.

    python tools/audio_eval/build_set.py --out D:/eva-avatar/audio-testset [--seed 7] [--scale 1.0]

Each clip is a scene (a few to ~60 s): the person ("owner", near the microphone), other people in the room
("guest", further away), a call coming out of the speakers ("call", phone band, room echo), Eva's own voice
leaking back ("eva", with the clean signal she played saved beside it), noise and silence. Every spoken line is
an event with its words, the time of every word, who said it and whether it was meant for Eva.

Who a line is meant for (the rule the labels follow, written before any tuning):
  * Eva, a call and a guest are never talking to Eva -- unless the line says her name.
  * The owner is talking to Eva when the line says her name, or answers a question Eva has just asked
    (within 8 s), or, when nobody else has spoken in the last 30 s, asks for something or asks a question.
  * The owner thinking aloud or talking to someone else is not meant for Eva.
"""
import argparse
import json
import os
import random
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import corpus as C          # noqa: E402
import synth                # noqa: E402

R = synth.RATE
EDGE_VOICES = ['en-AU-WilliamMultilingualNeural', 'en-AU-NatashaNeural', 'en-CA-ClaraNeural', 'en-CA-LiamNeural',
               'en-HK-YanNeural', 'en-HK-SamNeural', 'en-IN-NeerjaNeural', 'en-IN-PrabhatNeural', 'en-IE-ConnorNeural',
               'en-US-AvaNeural', 'en-US-AndrewNeural', 'en-US-EmmaNeural', 'en-US-BrianNeural',
               'en-KE-AsiliaNeural', 'en-KE-ChilembaNeural', 'en-NZ-MitchellNeural', 'en-NZ-MollyNeural',
               'en-NG-AbeoNeural', 'en-NG-EzinneNeural', 'en-PH-JamesNeural', 'en-PH-RosaNeural', 'en-SG-LunaNeural',
               'en-SG-WayneNeural', 'en-ZA-LeahNeural', 'en-ZA-LukeNeural', 'en-TZ-ElimuNeural', 'en-TZ-ImaniNeural',
               'en-GB-HollieNeural', 'en-GB-OliverNeural', 'en-US-AnaNeural', 'en-US-AriaNeural',
               'en-US-ChristopherNeural', 'en-US-EricNeural', 'en-US-GuyNeural', 'en-US-JennyNeural',
               'en-US-MichelleNeural', 'en-US-RogerNeural', 'en-US-SteffanNeural']
RATES = ["-25%", "-10%", "+0%", "+0%", "+15%", "+30%"]

# How many clips of each kind (a floor of 2000 in all; raise any kind where the results show a gap)
PLAN = {"short": 230, "command": 240, "long": 180, "pause": 260, "turns": 190, "overlap": 150, "echo": 200,
        "call": 200, "noise_cmd": 150, "noise": 110, "silence": 60, "aside": 120, "followup": 110}


class Scene:
    """A timeline being written: events (labels) and the jobs needed to render them."""

    def __init__(self, rnd, kind, owner):
        self.rnd, self.kind, self.owner = rnd, kind, owner
        self.t = rnd.uniform(1.0, 2.0)               # the capture loop skips its first 0.5 s
        self.events, self.noise = [], None

    def say(self, spk, text, *, voice=None, rate=None, addressed=False, gap=(0.6, 1.6), at=None, part2=None,
            pause=None):
        voice = voice or (self.owner if spk == "owner" else "eva")
        rate = rate or ("+0%" if spk == "eva" else self.rnd.choice(RATES))
        ev = {"spk": spk, "voice": voice, "rate": rate, "text": text, "addressed": bool(addressed)}
        if at is None:
            ev["gap"] = round(self.rnd.uniform(*gap), 3)          # after the previous line ends
        else:
            ev["after_start"] = round(at, 3)                      # this long after the previous line starts
        if part2:
            ev["part2"], ev["pause"] = part2, round(pause, 3)
        self.events.append(ev)
        return ev


def build_scene(kind, rnd, voices):
    owner = rnd.choice(voices)
    sc = Scene(rnd, kind, owner)
    other = lambda: rnd.choice([v for v in voices if v != owner])   # noqa: E731
    if kind == "short":
        sc.say("owner", C.short(rnd), addressed=True)
    elif kind == "command":
        sc.say("owner", C.command(rnd), addressed=True)
    elif kind == "long":
        sc.say("owner", C.long_request(rnd, rnd.choice([2, 3, 4, 5])), addressed=True)
    elif kind == "pause":
        a, b = C.pause_split(rnd)
        sc.say("owner", a, part2=b, pause=rnd.choice([0.7, 1.0, 1.4, 1.8, 2.3, 2.8]), addressed=True)
    elif kind == "aside":           # alone, thinking aloud: not a request
        sc.say("owner", C.aside(rnd), addressed=False)
        if rnd.random() < 0.4:
            sc.say("owner", C.command(rnd), addressed=True, gap=(2.5, 5.0))
    elif kind == "turns":           # a guest in the room; the owner talks to the guest, now and then to Eva
        g = other()
        for i in range(rnd.choice([2, 3, 4])):
            sc.say("guest", C.aside(rnd), voice=g, gap=(0.4, 1.2))
            if rnd.random() < 0.45:
                sc.say("owner", C.named(C.command(rnd), rnd), addressed=True, gap=(0.4, 1.2))
            else:
                sc.say("owner", C.aside(rnd), gap=(0.4, 1.2))
    elif kind == "overlap":         # the guest talks over the owner
        g = other()
        named = rnd.random() < 0.6
        text = C.named(C.command(rnd), rnd) if named else C.command(rnd)
        sc.say("owner", text, addressed=True)          # nobody spoke before it: hers either way
        sc.say("guest", C.aside(rnd), voice=g, at=rnd.uniform(0.5, 2.0))
    elif kind == "echo":            # Eva speaking; her voice reaches the microphone
        sc.say("eva", C.eva_line(rnd))
        r = rnd.random()
        if r < 0.3:
            sc.say("owner", C.short(rnd) if rnd.random() < 0.5 else C.command(rnd), addressed=True,
                   at=rnd.uniform(0.8, 1.8))                                   # talks over her
        elif r < 0.6:
            sc.say("owner", C.command(rnd), addressed=True, gap=(1.0, 3.0))    # after she finished
        if rnd.random() < 0.3:
            sc.say("eva", C.eva_line(rnd), gap=(1.5, 4.0))
    elif kind == "call":            # a call on the speakers; the owner answers the call, or speaks to Eva
        c1, c2 = other(), other()
        for i in range(rnd.choice([2, 3, 4])):
            sc.say("call", C.call_line(rnd), voice=rnd.choice([c1, c2]), gap=(0.3, 1.0))
            r = rnd.random()
            if r < 0.35:
                sc.say("owner", C.aside(rnd), gap=(0.3, 1.0))
            elif r < 0.6:
                sc.say("owner", C.named(C.command(rnd), rnd), addressed=True, gap=(0.3, 1.0))
    elif kind == "followup":        # Eva asks; the owner answers her
        sc.say("eva", C.eva_question(rnd))
        sc.say("owner", C.answer(rnd), addressed=True, gap=(0.5, 3.0))
    elif kind == "noise_cmd":
        sc.say("owner", C.command(rnd) if rnd.random() < 0.7 else C.short(rnd), addressed=True)
    sc.noise = {"noise": rnd.choice(["fan", "pink", "babble", "keys", "music", "white"]),
                "snr": rnd.choice([25, 20, 15, 10, 5])} if kind in ("noise_cmd", "noise") else \
        ({"noise": rnd.choice(["fan", "pink", "keys"]), "snr": rnd.choice([35, 30, 25])} if rnd.random() < 0.3 else None)
    if kind == "noise":
        sc.t = rnd.uniform(6, 14)
    if kind == "silence":
        sc.t = rnd.uniform(4, 12)
    return sc


# ---- rendering --------------------------------------------------------------------------------------------
def active_rms(x):
    if not len(x):
        return 1e-9
    f = x[: len(x) // 320 * 320].reshape(-1, 320)
    e = np.sqrt((f ** 2).mean(axis=1) + 1e-12)
    return float(np.sqrt(np.mean(e[e > e.max() * 0.1] ** 2))) if e.max() > 0 else 1e-9


def reverb(x, rnd, rt60):
    n = int(R * rt60)
    ir = np.random.default_rng(rnd.randrange(1 << 30)).standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    ir[0] = 1.0 / 0.3
    ir *= 0.3 / np.sqrt((ir ** 2).sum())
    size = 1 << int(np.ceil(np.log2(len(x) + n)))
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[: len(x) + n]
    return y.astype(np.float32)


def band(x, lo, hi):
    size = 1 << int(np.ceil(np.log2(max(2, len(x)))))
    X = np.fft.rfft(x, size)
    f = np.fft.rfftfreq(size, 1.0 / R)
    X[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(X, size)[: len(x)].astype(np.float32)


def noise(kind, n, rnd):
    g = np.random.default_rng(rnd.randrange(1 << 30))
    if kind == "white":
        return g.standard_normal(n).astype(np.float32)
    if kind in ("pink", "fan"):
        X = np.fft.rfft(g.standard_normal(n))
        f = np.maximum(np.fft.rfftfreq(n, 1.0 / R), 20)
        X /= np.sqrt(f) if kind == "pink" else f ** 0.9
        y = np.fft.irfft(X, n)
        if kind == "fan":
            t = np.arange(n) / R
            y = y / (np.abs(y).max() + 1e-9) + 0.3 * np.sin(2 * np.pi * rnd.choice([50, 60, 100, 120]) * t)
        return y.astype(np.float32)
    if kind == "keys":
        y = g.standard_normal(n).astype(np.float32) * 0.02
        for p in g.integers(0, n - 400, size=max(1, n // 2500)):
            y[p:p + 400] += g.standard_normal(400).astype(np.float32) * np.exp(-np.arange(400) / 60.0)
        return y
    if kind == "music":
        t = np.arange(n) / R
        y = np.zeros(n, np.float32)
        for i in range(0, n, R // 2):
            f0 = 220 * 2 ** (rnd.choice([0, 3, 5, 7, 10, 12]) / 12)
            seg = slice(i, min(n, i + R // 2))
            y[seg] += sum(np.sin(2 * np.pi * f0 * k * t[seg]) / k for k in (1, 2, 3))
        return y
    return g.standard_normal(n).astype(np.float32)   # babble is mixed in render() from voices


def render(sc, cache, rnd, voices):
    """-> (mic int16, eva playback int16 or None, events with absolute word times)."""
    parts, events = [], []
    prev_start, prev_end = sc.t, sc.t
    for ev in sc.events:
        a, words = cache.get(ev["voice"], ev["rate"], ev["text"])
        n_audio = len(a) + (int((ev["pause"] + 0.05) * R) + len(cache.get(ev["voice"], ev["rate"], ev["part2"])[0])
                            if ev.get("part2") else 0)
        start = prev_start + ev["after_start"] if "after_start" in ev else prev_end + ev["gap"]
        ev = dict(ev, start=round(start, 3))
        prev_start, prev_end = start, max(prev_end, start + n_audio / R)
        ws = [[w, s + ev["start"], e + ev["start"]] for w, s, e in words]
        audio = a
        if ev.get("part2"):
            b, w2 = cache.get(ev["voice"], ev["rate"], ev["part2"])
            a_end = (words[-1][2] if words else len(a) / R) + 0.05
            a = a[: int(a_end * R)]
            off = a_end + ev["pause"]
            audio = np.concatenate([a, np.zeros(int(ev["pause"] * R), np.float32), b])
            ws += [[w, s + off + ev["start"], e + off + ev["start"]] for w, s, e in w2]
        ev = dict(ev, words=[[w, round(s, 3), round(e, 3)] for w, s, e in ws],
                  end=round(ev["start"] + len(audio) / R, 3))
        events.append(ev)
        parts.append((ev, audio))
    end = max([e["end"] for e in events] + [sc.t]) + rnd.uniform(2.5, 4.0)
    n = int(end * R)
    mic = np.zeros(n, np.float32)
    play = np.zeros(n, np.float32)
    owner_level = rnd.uniform(400, 2500) / 32768.0
    any_eva = False
    for ev, audio in parts:
        x = audio / active_rms(audio)
        spk = ev["spk"]
        if spk == "owner":
            y, level = x, owner_level * rnd.uniform(0.8, 1.2)
        elif spk == "guest":
            y, level = reverb(x, rnd, rnd.uniform(0.3, 0.6)), owner_level * rnd.uniform(0.15, 0.7)
        elif spk == "call":
            y = np.tanh(2.0 * band(x, 300, 3400)) / 2.0
            y, level = reverb(y, rnd, rnd.uniform(0.2, 0.45)), owner_level * rnd.uniform(0.1, 1.2)
        else:                                            # eva: played on the speakers, back into the mic
            s = int(ev["start"] * R)
            k = min(len(x), n - s)
            play[s:s + k] += x[:k] * 0.2
            any_eva = True
            y, level = reverb(x, rnd, rnd.uniform(0.2, 0.5)), owner_level * rnd.uniform(0.05, 1.0)
        s = int(ev["start"] * R)
        k = min(len(y), n - s)
        mic[s:s + k] += y[:k] * level
    if sc.noise:
        nz = noise(sc.noise["noise"], n, rnd)
        if sc.noise["noise"] == "babble":
            nz = np.zeros(n, np.float32)
            for _ in range(4):
                v = rnd.choice(voices)
                txt = rnd.choice(BABBLE)
                a, _w = cache.get(v, "+0%", txt)
                a = reverb(a / active_rms(a), rnd, 0.6)
                s = rnd.randrange(0, max(1, n - len(a)))
                nz[s:s + len(a)] += a[: n - s]
        nz = nz / (np.sqrt(np.mean(nz ** 2)) + 1e-9)
        mic += nz * owner_level * 10 ** (-sc.noise["snr"] / 20)
    mic += np.random.default_rng(rnd.randrange(1 << 30)).standard_normal(n).astype(np.float32) * rnd.uniform(2, 8) / 32768
    to16 = lambda v: np.clip(v * 32768, -32768, 32767).astype(np.int16)   # noqa: E731
    return to16(mic), (to16(play) if any_eva else None), events, owner_level


def write_wav(path, x):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(R)
        w.writeframes(x.tobytes())


BABBLE = []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="D:/eva-avatar/audio-testset")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scale", type=float, default=1.0)
    args = ap.parse_args()
    rnd = random.Random(args.seed)
    cache = synth.Cache(os.path.join(args.out, "tts-cache"))
    os.makedirs(os.path.join(args.out, "clips"), exist_ok=True)
    BABBLE.extend(C.call_line(random.Random(i)) for i in range(12))
    scenes = []
    for kind, count in PLAN.items():
        for i in range(int(round(count * args.scale))):
            scenes.append((f"{kind}-{i:04d}", build_scene(kind, rnd, EDGE_VOICES)))
    # enrolment: three requests per voice that ever speaks as the owner
    enroll = {v: [C.command(random.Random(hash(v) % 1000 + i)) for i in range(3)] for v in EDGE_VOICES}
    jobs = [(e["voice"], e["rate"], e["text"]) for _, sc in scenes for e in sc.events if e["spk"] != "eva"]
    jobs += [(e["voice"], e["rate"], e["part2"]) for _, sc in scenes for e in sc.events if e.get("part2")]
    jobs += [(v, "+0%", t) for v, ts in enroll.items() for t in ts]
    jobs += [(v, "+0%", t) for v in EDGE_VOICES for t in BABBLE]
    print(f"{len(scenes)} scenes; rendering {len(set(jobs))} voice lines ...", flush=True)
    made, missing = synth.render_edge(cache, jobs)
    print(f"  made {made} new; {len(missing)} could not be made", flush=True)
    if missing:
        gone = set(missing)
        need = lambda sc: {(e["voice"], e["rate"], e["text"]) for e in sc.events if e["spk"] != "eva"} | \
            {(e["voice"], e["rate"], e["part2"]) for e in sc.events if e.get("part2")}      # noqa: E731
        before = len(scenes)
        scenes = [(cid, sc) for cid, sc in scenes if not (need(sc) & gone)]
        print(f"  {before - len(scenes)} scenes dropped for lines that could not be made", flush=True)
        BABBLE[:] = [t for t in BABBLE if all((v, "+0%", t) not in gone for v in EDGE_VOICES)]
    made = synth.render_eva(cache, [e["text"] for _, sc in scenes for e in sc.events if e["spk"] == "eva"])
    print(f"  made {made} new lines in Eva's voice", flush=True)
    os.makedirs(os.path.join(args.out, "enroll"), exist_ok=True)
    for v, ts in enroll.items():
        audio = np.concatenate([cache.get(v, "+0%", t)[0] / active_rms(cache.get(v, "+0%", t)[0]) * 0.03 for t in ts])
        write_wav(os.path.join(args.out, "enroll", v + ".wav"), np.clip(audio * 32768, -32768, 32767).astype(np.int16))
    with open(os.path.join(args.out, "manifest.jsonl"), "w", encoding="utf-8") as man:
        for cid, sc in scenes:
            mic, play, events, level = render(sc, cache, rnd, EDGE_VOICES)
            write_wav(os.path.join(args.out, "clips", cid + ".wav"), mic)
            if play is not None:
                write_wav(os.path.join(args.out, "clips", cid + ".eva.wav"), play)
            man.write(json.dumps({"id": cid, "kind": sc.kind, "owner": sc.owner, "noise": sc.noise,
                                  "seconds": round(len(mic) / R, 2), "eva_playback": play is not None,
                                  "events": events}, ensure_ascii=False) + "\n")
    print(f"wrote {len(scenes)} clips to {args.out}", flush=True)


if __name__ == "__main__":
    main()
