"""Eva -- her voice from NVIDIA's free Magpie speech synthesis (same key as her model).

2026-10-28 (tools/tts_trial.py, four lines from one word to a long sentence): time to the first audio was
1.43 s on average with the Microsoft Edge voice and about 0.5 s with Magpie (0.21 s streaming). Eva speaks
sentence by sentence and prepares the next while one plays (core/speaker.py), so the first sentence's
synthesis is what the person waits for.

    config.TTS_BACKEND = "nvidia" | "edge"
    config.TTS_NVIDIA_VOICE = "Magpie-Multilingual.EN-US.Aria" (also .Mia, .Jason, ... with moods: .Mia.Calm)

synthesize(text) -> path of a .wav (the caller deletes it), or raises; voice.synthesize then falls back to
the Edge voice, then the Windows voice. After a failure it rests TTS_NVIDIA_RETRY_SECONDS.
Needs: pip install nvidia-riva-client.
"""
import os
import tempfile
import threading
import time
import wave

import config
from logger import Rest, get_logger, plain_error

log = get_logger(__name__)

SERVER = "grpc.nvcf.nvidia.com:443"
FUNCTION_ID = "877104f7-e885-42b9-8de8-f6e4c6303969"      # magpie-tts-multilingual (build.nvidia.com)
RATE = 44100

_state = {"service": None, "resting_until": 0.0}
_lock = threading.Lock()
_rest = Rest()


def enabled() -> bool:
    return str(getattr(config, "TTS_BACKEND", "edge")).lower() == "nvidia"


def resting(clock=time.monotonic) -> bool:
    return clock() < _state["resting_until"]


def _key():
    try:
        import secret_store
        k = secret_store.get("NVIDIA_API_KEY", "")
        if k:
            return k
    except Exception:
        pass
    return getattr(config, "NVIDIA_API_KEY", "")


def _service():
    import riva.client
    with _lock:
        if _state["service"] is None:
            auth = riva.client.Auth(uri=SERVER, use_ssl=True,
                                    metadata_args=[["function-id", FUNCTION_ID], ["authorization", f"Bearer {_key()}"]])
            _state["service"] = riva.client.SpeechSynthesisService(auth)
        return _state["service"]


def younger(pcm: bytes, factor: float) -> bytes:
    """The same words from a smaller speaker: played `factor` times faster, which raises the pitch AND the resonances of
    the throat together. Raising the pitch alone sounds like a machine; this sounds like a younger person."""
    if abs(factor - 1.0) < 0.005 or len(pcm) < 4:
        return pcm
    import numpy as np
    x = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float32)
    at = np.arange(int(len(x) / factor), dtype=np.float64) * factor
    return np.clip(np.interp(at, np.arange(len(x)), x), -32768, 32767).astype(np.int16).tobytes()


_pool = None


def _in_time(fn, seconds):
    """fn() within `seconds`, or TimeoutError. 2026-12-22 12:08: her greeting waited 35 s for a service that was down."""
    global _pool
    import concurrent.futures as cf
    if _pool is None:
        _pool = cf.ThreadPoolExecutor(max_workers=3, thread_name_prefix="tts-nvidia")
    try:
        return _pool.submit(fn).result(timeout=seconds)
    except cf.TimeoutError:
        raise TimeoutError(f"no sound within {seconds:.0f} s") from None


def synthesize(text: str, clock=time.monotonic) -> str:
    if resting(clock):
        raise RuntimeError("NVIDIA voice resting after a failure")
    voice = str(getattr(config, "TTS_NVIDIA_VOICE", "") or "Magpie-Multilingual.EN-US.Aria")
    try:
        import riva.client
        try:
            import providers
            providers.pace("nvidia/tts")
        except Exception:
            pass
        t = clock()
        limit = float(getattr(config, "TTS_NVIDIA_DEADLINE", 3.0)) + len(text) / 200.0
        audio = _in_time(lambda: _service().synthesize(text, voice, "en-US", sample_rate_hz=RATE,
                                                       encoding=riva.client.AudioEncoding.LINEAR_PCM).audio, limit)
        if not audio:
            raise RuntimeError("no audio came back")
        fd, path = tempfile.mkstemp(prefix="eva_tts_", suffix=".wav")
        os.close(fd)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(younger(audio, float(getattr(config, "TTS_YOUTH", 1.0) or 1.0)))
        log.info(f"NVIDIA voice: {len(text)} chars in {clock() - t:.2f} s")
        _rest.worked()
        return path
    except Exception as e:
        _state["resting_until"] = clock() + _rest.failed(getattr(config, "TTS_NVIDIA_RETRY_SECONDS", 120))
        with _lock:
            _state["service"] = None
        log.warning(f"NVIDIA voice not answering ({plain_error(e)}) -- using the Edge voice for now")
        raise
