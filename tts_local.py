"""Eva -- her own voice, made on this PC (Supertonic 3, ONNX, voice F4; chosen by the person on 2026-12-22).

Until then her voice lived on other people's servers: when NVIDIA's was down she was silent for seconds and then spoke
with somebody else's voice. This one is always the same and always there. The model (about 390 MB) is downloaded once,
in the background, to ~/.cache/supertonic3; until it is there voice.synthesize uses the online voices as before.
Measured on two slow server cores: a short reply in about 1 s, 0.45 s of work per second of speech.

    warm()                 at start: loads (or first downloads) on a thread; returns at once
    enabled() / ready()
    synthesize(text)       path of a .wav (the caller deletes it); raises when it is not ready or fails

Package: supertonic (MIT); model: OpenRAIL-M (use restrictions on harm and deception). Pinned by the package to one revision.
"""
import os
import tempfile
import threading
import time
import wave

import config
from logger import get_logger, plain_error

log = get_logger(__name__)

RETRY_SECONDS = 600                 # after a failed load or download
LOAD_WAIT_SECONDS = 6.0             # a line said while the model is being read from disk waits this long at most

_state = {"engine": None, "styles": {}, "thread": None, "again_at": 0.0, "downloading": False}
_lock, _speaking = threading.Lock(), threading.Lock()
_loaded = threading.Event()


def enabled() -> bool:
    return str(getattr(config, "TTS_BACKEND", "edge")).lower() == "local"


def ready() -> bool:
    return _state["engine"] is not None


def threads() -> int:
    """Half the processor: she moves, listens and speaks at the same time."""
    return max(2, min(4, (os.cpu_count() or 4) // 2))


def _open():
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    from supertonic import TTS
    from supertonic.loader import get_cache_dir, has_all_onnx_modules
    if not has_all_onnx_modules(get_cache_dir()):
        _state["downloading"] = True
        log.info("Her own voice is being downloaded (about 390 MB, once). Until then she uses the online voice.")
    return TTS(auto_download=True, intra_op_num_threads=threads())


def _load(opener):
    t = time.monotonic()
    try:
        engine = opener()
        engine.synthesize("Hello.", _style(engine), total_steps=2, lang="en")     # the first line is the slow one: now
        _state["engine"] = engine
        log.info(f"Her own voice ({_voice()}) is ready on this PC, {time.monotonic() - t:.1f} s.")
    except Exception as e:
        _state["again_at"] = time.monotonic() + RETRY_SECONDS
        log.warning(f"Her own voice could not be loaded ({plain_error(e)}) -- using the online voice.")
    finally:
        _state["downloading"], _state["thread"] = False, None
        _loaded.set()


def warm(opener=None):
    with _lock:
        if ready() or _state["thread"] or time.monotonic() < _state["again_at"]:
            return
        _loaded.clear()
        _state["thread"] = threading.Thread(target=_load, args=(opener or _open,), name="eva-own-voice", daemon=True)
        _state["thread"].start()


def _voice() -> str:
    return str(getattr(config, "TTS_LOCAL_STYLE", "F4") or "F4")


def _style(engine):
    name = _voice()
    if name not in _state["styles"]:
        _state["styles"][name] = engine.get_voice_style(name)
    return _state["styles"][name]


def synthesize(text: str) -> str:
    if not ready():
        warm()
        if _state["downloading"] or not _loaded.wait(LOAD_WAIT_SECONDS) or not ready():
            raise RuntimeError("her own voice is not ready yet")
    import numpy as np
    engine, t = _state["engine"], time.monotonic()
    with _speaking:                                          # one line at a time: two would each take twice as long
        sound, _ = engine.synthesize(text, _style(engine), lang="en",
                                     total_steps=int(getattr(config, "TTS_LOCAL_STEPS", 8)),
                                     speed=float(getattr(config, "TTS_LOCAL_SPEED", 1.05)))
    x = np.asarray(sound, dtype=np.float32).reshape(-1)
    if x.size < 100:
        raise RuntimeError("no sound came out")
    rate = int(getattr(engine, "sample_rate", 44100))
    fd, path = tempfile.mkstemp(prefix="eva_tts_", suffix=".wav")
    os.close(fd)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    log.info(f"Her own voice: {len(text)} chars in {time.monotonic() - t:.2f} s")
    return path
