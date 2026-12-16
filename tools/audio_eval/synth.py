"""Speech for the test set, made offline into files (never played): Microsoft neural voices (edge-tts) with the
time of every word, and Eva's own voice (her NVIDIA voice) for the lines she says. Every rendering is cached by
(voice, rate, text), so a rebuild is fast and reproducible."""
import asyncio
import hashlib
import json
import os
import subprocess

import numpy as np

RATE = 16000


def _key(*parts):
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]


def decode(path_in):
    """Any audio file -> float32 mono at 16 kHz (ffmpeg)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path_in, "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class Cache:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def paths(self, voice, rate, text):
        k = _key(voice, rate, text)
        return os.path.join(self.folder, k + ".npy"), os.path.join(self.folder, k + ".json")

    def get(self, voice, rate, text):
        a, j = self.paths(voice, rate, text)
        if os.path.exists(a) and os.path.exists(j):
            with open(j, encoding="utf-8") as f:
                return np.load(a), json.load(f)
        return None

    def put(self, voice, rate, text, audio, words):
        a, j = self.paths(voice, rate, text)
        np.save(a, audio.astype(np.float32))
        with open(j, "w", encoding="utf-8") as f:
            json.dump(words, f)


async def _edge_one(cache, voice, rate, text, sem):
    if cache.get(voice, rate, text) is not None:
        return
    import edge_tts
    async with sem:
        for attempt in range(4):
            try:
                com = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
                mp3, words = bytearray(), []
                async for chunk in com.stream():
                    if chunk["type"] == "audio":
                        mp3.extend(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        s = chunk["offset"] / 1e7
                        words.append([chunk["text"], round(s, 3), round(s + chunk["duration"] / 1e7, 3)])
                tmp = cache.paths(voice, rate, text)[0] + ".mp3"
                with open(tmp, "wb") as f:
                    f.write(bytes(mp3))
                audio = decode(tmp)
                os.remove(tmp)
                cache.put(voice, rate, text, audio, words)
                return
            except Exception:
                await asyncio.sleep(1.5 * (attempt + 1))
        return False


def render_edge(cache, jobs, parallel=6, passes=4):
    """jobs: iterable of (voice, rate, text). Renders what the cache lacks; a line the service refuses is
    tried again in a later, slower pass. -> (made, still missing)"""
    jobs = list(dict.fromkeys(jobs))
    made = 0
    for p in range(passes):
        todo = [j for j in jobs if cache.get(*j) is None]
        if not todo:
            break

        async def run():
            sem = asyncio.Semaphore(max(1, parallel >> p))
            await asyncio.gather(*[_edge_one(cache, v, r, t, sem) for v, r, t in todo])
        asyncio.run(run())
        made += len(todo) - sum(cache.get(*j) is None for j in todo)
    return made, [j for j in jobs if cache.get(*j) is None]


def render_eva(cache, texts):
    """Eva's lines in her own voice (NVIDIA). Word times are spread evenly (only the echo needs them)."""
    import tts_nvidia
    made = 0
    for t in dict.fromkeys(texts):
        if cache.get("eva", "+0%", t) is not None:
            continue
        path = tts_nvidia.synthesize(t)
        try:
            audio = decode(path)
        finally:
            os.remove(path)
        ws = t.split()
        dur = len(audio) / RATE
        step = dur / max(1, len(ws))
        cache.put("eva", "+0%", t, audio, [[w, round(i * step, 3), round((i + 1) * step, 3)] for i, w in enumerate(ws)])
        made += 1
    return made
