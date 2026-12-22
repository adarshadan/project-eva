"""Eva -- her hearing on this PC: NVIDIA's Parakeet TDT 0.6B v2 (English), ONNX, int8.

2026-12-22, the person: "I ask her to open Claude desktop, it is hearing cloud desktop ... I had to spell it out".
NVIDIA's server was down, so Google was listening. The person's own 20 kept phrases, tried here: "Claude, Claude, I
meant Claude" (Google: "plot plot I meant cloud"), "open up the Wordle game" ("the model game"), silence on silence.
0.3 s a phrase on two slow server cores, 0.09 s of work per second of speech. Nothing leaves the PC.

    warm()              at start: loads (or first downloads, about 620 MB) on a thread; returns at once
    enabled() / ready()
    transcribe(raw)     16 kHz 16-bit mono -> text ("" = nothing said); None while it is not ready

Package: onnx-asr (MIT). Model: CC-BY-4.0, NVIDIA; ONNX by istupakov, one pinned revision.
"""
import os
import threading
import time

import config
from logger import get_logger, plain_error

log = get_logger(__name__)

MODEL, REPO = "nemo-parakeet-tdt-0.6b-v2", "istupakov/parakeet-tdt-0.6b-v2-onnx"
REVISION = "5493f90c6c3e427f793f61f4529a9d4038c54ca6"
FILES = ["config.json", "vocab.txt", "*.int8.onnx"]
RETRY_SECONDS = 600

_state = {"model": None, "thread": None, "again_at": 0.0}
_lock, _using = threading.Lock(), threading.Lock()


def enabled() -> bool:
    return str(getattr(config, "STT_BACKEND", "google")).lower() == "own"


def ready() -> bool:
    return _state["model"] is not None


def _folder():
    return os.path.join(os.path.expanduser("~"), ".eva", "models", "parakeet-tdt-0.6b-v2")


def _open():
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    import onnx_asr
    import onnxruntime as ort
    folder, done = _folder(), os.path.join(_folder(), ".complete")
    if not os.path.exists(done):
        from huggingface_hub import snapshot_download
        log.info("Her hearing is being downloaded (about 620 MB, once). Until then Google's recogniser listens.")
        snapshot_download(repo_id=REPO, revision=REVISION, allow_patterns=FILES, local_dir=folder)
        with open(done, "w") as f:
            f.write(REVISION)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(2, min(4, (os.cpu_count() or 4) // 2))
    return onnx_asr.load_model(MODEL, folder, quantization="int8", sess_options=opts, providers=["CPUExecutionProvider"])


def _load(opener):
    import numpy as np
    t = time.monotonic()
    try:
        model = opener()
        model.recognize(np.zeros(16000, np.float32), sample_rate=16000)
        _state["model"] = model
        log.info(f"Her own hearing is ready on this PC, {time.monotonic() - t:.1f} s.")
    except Exception as e:
        _state["again_at"] = time.monotonic() + RETRY_SECONDS
        log.warning(f"Her own hearing could not be loaded ({plain_error(e)}) -- Google's recogniser listens.")
    finally:
        _state["thread"] = None


def warm(opener=None):
    with _lock:
        if ready() or _state["thread"] or time.monotonic() < _state["again_at"]:
            return
        _state["thread"] = threading.Thread(target=_load, args=(opener or _open,), name="eva-own-hearing", daemon=True)
        _state["thread"].start()


def transcribe(raw: bytes):
    model = _state["model"]
    if model is None:
        warm()
        return None
    import numpy as np
    x = np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768.0
    if x.size < 1600:
        return ""
    t = time.monotonic()
    with _using:
        text = str(model.recognize(x, sample_rate=16000) or "").strip()
    log.info(f"Her own hearing: {text!r} ({x.size / 16000:.1f} s of sound in {time.monotonic() - t:.2f} s)")
    return text
