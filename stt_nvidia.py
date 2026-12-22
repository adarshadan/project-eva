"""Eva -- speech-to-text with NVIDIA's free speech recognisers (same key as her model).

2026-10-28: the kept phrases (~/.eva/hearing) showed the start of the voice is captured, yet the free
Google recogniser misheard words ("Centre button" for "enter button"). build.nvidia.com serves speech
recognisers over Riva gRPC with the NVIDIA key; tools/asr_trial.py compares them on the kept phrases.

    config.STT_BACKEND = "nvidia"
    config.STT_NVIDIA_MODEL = "parakeet-tdt-0.6b-v2" | "whisper-large-v3" | "canary-1b"

transcribe(wav_bytes) -> text ("" = heard nothing), or None when the service could not be used -- then
voice.recognize falls back to Google, so hearing never stops because a service is down. After a failure
it rests STT_NVIDIA_RETRY_SECONDS before trying again. Needs: pip install nvidia-riva-client.
"""
import threading
import time

import config
from logger import Rest, get_logger, plain_error

log = get_logger(__name__)

SERVER = "grpc.nvcf.nvidia.com:443"
MODELS = {"whisper-large-v3": ("b702f636-f60c-4a3d-a6f4-f3568c13bd7d", "en"),
          "parakeet-tdt-0.6b-v2": ("d3fe9151-442b-4204-a70d-5fcc597fd610", "en-US"),
          "canary-1b": ("b0e8b4a5-217c-40b7-9b96-17d84e666317", "en-US")}

_state = {"service": None, "model": None, "resting_until": 0.0, "gone": set()}
_lock = threading.Lock()
_rest = Rest()


def enabled() -> bool:
    return str(getattr(config, "STT_BACKEND", "google")).lower() == "nvidia"


def _key():
    try:
        import secret_store
        k = secret_store.get("NVIDIA_API_KEY", "")
        if k:
            return k
    except Exception:
        pass
    return getattr(config, "NVIDIA_API_KEY", "")


def _service(model):
    import riva.client
    with _lock:
        if _state["service"] is None or _state["model"] != model:
            fid = MODELS[model][0]
            auth = riva.client.Auth(uri=SERVER, use_ssl=True,
                                    metadata_args=[["function-id", fid], ["authorization", f"Bearer {_key()}"]])
            _state["service"], _state["model"] = riva.client.ASRService(auth), model
        return _state["service"]


def latin(text) -> bool:
    """Is this written in Latin letters? (2026-10-28 10:18: canary-1b wrote an English sentence in
    Devanagari -- "बड्डी इट्स ओपन ..." for "Buddy, it's open ..." -- and the model could not use it.)"""
    letters = [c for c in str(text or "") if c.isalpha()]
    if not letters:
        return True
    return sum(1 for c in letters if c.isascii() or "\u00c0" <= c <= "\u024f") / len(letters) >= 0.6


def _recognise(model, wav, clock):
    import riva.client
    try:
        import providers
        providers.pace("nvidia/asr")              # the same per-key budget as every other request
    except Exception:
        pass
    cfg = riva.client.RecognitionConfig(language_code=MODELS[model][1], max_alternatives=1,
                                        enable_automatic_punctuation=True, audio_channel_count=1,
                                        sample_rate_hertz=16000,
                                        encoding=riva.client.AudioEncoding.LINEAR_PCM)
    t = clock()
    resp = _service(model).offline_recognize(wav, cfg)
    text = " ".join(r.alternatives[0].transcript.strip() for r in resp.results if r.alternatives).strip()
    log.info(f"NVIDIA {model} heard {text!r} in {clock() - t:.2f} s")
    return text


def retired(e) -> bool:
    """The service says this model is not there any more (gRPC NOT_FOUND): no point trying it again.
    2026-12-16: canary-1b answered every phrase with NOT_FOUND, so every phrase went to Google."""
    try:
        code = e.code()
        if getattr(code, "name", "") == "NOT_FOUND":
            return True
    except Exception:
        pass
    return "NOT_FOUND" in str(e) or "NotFound" in str(e)


def chain():
    """The models to try, in order: the chosen one, then STT_NVIDIA_FALLBACK_MODELS, without any that are gone."""
    first = str(getattr(config, "STT_NVIDIA_MODEL", "parakeet-tdt-0.6b-v2"))
    rest = list(getattr(config, "STT_NVIDIA_FALLBACK_MODELS", ("whisper-large-v3",)) or ())
    out = []
    for m in [first] + rest:
        if m not in MODELS:
            if m == first:
                log.warning(f"Unknown STT_NVIDIA_MODEL {m!r}")
            continue
        if m not in out and m not in _state.setdefault("gone", set()):
            out.append(m)
    return out


def transcribe(wav: bytes, clock=time.monotonic, recognise=None):
    if not enabled() or clock() < _state["resting_until"]:
        return None
    recognise = recognise or _recognise
    for model in chain():
        try:
            text = _transcribe(model, wav, clock, recognise)
            _rest.worked()
            return text
        except Exception as e:
            if retired(e):
                _state["gone"].add(model)
                with _lock:
                    _state["service"] = None
                log.warning(f"NVIDIA speech model {model} is no longer served (NOT_FOUND) -- not using it again "
                            f"this session")
                continue
            _state["resting_until"] = max(_state["resting_until"],      # a longer rest may be set already (voice.py)
                                          clock() + float(getattr(config, "STT_NVIDIA_RETRY_SECONDS", 60)))
            with _lock:
                _state["service"] = None
            log.warning(f"NVIDIA speech recognition not answering ({plain_error(e)}) -- using Google "
                        f"for a minute")
            return None
    return None


def _transcribe(model, wav, clock, recognise):
    text = recognise(model, wav, clock)
    retry = str(getattr(config, "STT_ENGLISH_RETRY_MODEL", "") or "")
    if text and not latin(text) and retry in MODELS and retry != model and retry not in _state["gone"]:
        again = recognise(retry, wav, clock)
        if again and latin(again):
            log.info(f"{model} answered in another script; using {retry}: {again!r}")
            text = again
    return text
