"""
Eva -- semantic turn detection (WO-006).

Uses Pipecat Smart Turn v3.2 (CPU int8 ONNX, BSD-2-Clause) to judge at a
microphone pause whether the person has finished speaking or only paused
mid-sentence. Loaded lazily on a worker thread on first use; any missing
dependency, download error, or size mismatch logs once and disables turn
detection for the rest of the session so Eva falls back to pause-length rules.
"""
import os
import threading
import urllib.request

from logger import get_logger

log = get_logger(__name__)

MODEL_NAME = "smart-turn-v3.2-cpu.onnx"
MODEL_URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"
MODEL_SIZE = 8679182
MODELS_DIR = os.path.join(os.path.expanduser("~"), ".eva", "models")
SAMPLE_RATE = 16000
MAX_SECONDS = 8


class TurnDetector:
    """Lazy, thread-safe wrapper around the Smart Turn ONNX model."""

    def __init__(self, model_dir=None, filename=MODEL_NAME, url=MODEL_URL,
                 expected_size=MODEL_SIZE, load_wait=0.2):
        self.model_dir = model_dir or MODELS_DIR
        self.filename = filename
        self.url = url
        self.expected_size = expected_size
        self.load_wait = float(load_wait)

        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._ready = threading.Event()
        self._loading = False
        self._failed = False
        self._logged_error = False
        self._np = None
        self._fe = None
        self._session = None

    @property
    def model_path(self):
        return os.path.join(self.model_dir, self.filename)

    def _fail(self, err):
        with self._lock:
            self._failed = True
            if not self._logged_error:
                self._logged_error = True
                log.warning(f"Turn detection unavailable ({err}); using pause-length rule for this session")
            self._ready.set()

    def _ensure_loading(self):
        with self._lock:
            if self._failed or self._session is not None or self._loading:
                return
            self._loading = True
            t = threading.Thread(target=self._load_worker, name="eva-turn-load", daemon=True)
            t.start()

    def _download(self, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": "Project-EVA/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp, open(tmp, "wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
            actual = os.path.getsize(tmp)
            if self.expected_size is not None and actual != self.expected_size:
                raise ValueError(f"unexpected model size {actual} bytes (expected {self.expected_size})")
            os.replace(tmp, dest)
            log.info(f"Turn detection model downloaded: {self.filename} ({actual} bytes)")
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise

    def _load_worker(self):
        try:
            import numpy as np
            import onnxruntime as ort
            from transformers import WhisperFeatureExtractor

            path = self.model_path
            if os.path.isfile(path) and self.expected_size is not None:
                actual = os.path.getsize(path)
                if actual != self.expected_size:
                    log.warning(f"Turn detection model size mismatch ({actual} != {self.expected_size}); re-downloading")
                    os.remove(path)
            if not os.path.isfile(path):
                self._download(path)

            so = ort.SessionOptions()
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            so.inter_op_num_threads = 1
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            session = ort.InferenceSession(path, sess_options=so)
            fe = WhisperFeatureExtractor(chunk_length=MAX_SECONDS)
            # Warm up feature extractor + ONNX runtime on the loader thread so the first real pause is fast.
            warm = fe(
                np.zeros(MAX_SECONDS * SAMPLE_RATE, dtype=np.float32),
                sampling_rate=SAMPLE_RATE,
                return_tensors="np",
                padding="max_length",
                max_length=MAX_SECONDS * SAMPLE_RATE,
                truncation=True,
                do_normalize=True,
            ).input_features.squeeze(0).astype(np.float32)
            session.run(None, {"input_features": np.expand_dims(warm, axis=0)})

            with self._lock:
                self._np = np
                self._fe = fe
                self._session = session
                self._ready.set()
            log.info(f"Turn detection ready: {self.filename} ({os.path.getsize(path)} bytes)")
        except Exception as e:
            self._fail(e)

    def wait_ready(self, timeout=None):
        """Start loading if needed and wait up to `timeout` seconds; return True if ready."""
        if self._failed:
            return False
        if self._session is not None:
            return True
        self._ensure_loading()
        self._ready.wait(timeout=timeout)
        return self._session is not None and not self._failed

    def complete(self, pcm16: bytes, rate: int) -> float | None:
        """Probability (0.0-1.0) that the turn in `pcm16` is finished, or None if unavailable."""
        if self._failed or not pcm16 or not rate or rate <= 0:
            return None
        if self._session is None:
            self._ensure_loading()
            if self.load_wait > 0:
                self._ready.wait(timeout=self.load_wait)
            if self._session is None or self._failed:
                return None

        try:
            np = self._np
            max_in_bytes = MAX_SECONDS * int(rate) * 2
            if len(pcm16) > max_in_bytes:
                pcm16 = pcm16[-max_in_bytes:]
            usable = len(pcm16) - (len(pcm16) % 2)
            if usable <= 0:
                return None

            raw = pcm16[:usable]
            if int(rate) != SAMPLE_RATE:
                try:
                    import audioop
                    raw, _ = audioop.ratecv(raw, 2, 1, int(rate), SAMPLE_RATE, None)
                    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                except ImportError:
                    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                    n_out = max(1, int(round(len(audio) * SAMPLE_RATE / float(rate))))
                    x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
                    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
                    audio = np.interp(x_new, x_old, audio).astype(np.float32)
            else:
                audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

            max_samples = MAX_SECONDS * SAMPLE_RATE
            if len(audio) > max_samples:
                audio = audio[-max_samples:]
            elif len(audio) < max_samples:
                audio = np.pad(audio, (max_samples - len(audio), 0), mode="constant", constant_values=0.0)

            with self._infer_lock:
                inputs = self._fe(
                    audio,
                    sampling_rate=SAMPLE_RATE,
                    return_tensors="np",
                    padding="max_length",
                    max_length=max_samples,
                    truncation=True,
                    do_normalize=True,
                )
                input_features = inputs.input_features.squeeze(0).astype(np.float32)
                input_features = np.expand_dims(input_features, axis=0)
                outputs = self._session.run(None, {"input_features": input_features})
            return float(outputs[0][0].item())
        except Exception as e:
            self._fail(e)
            return None


DETECTOR = TurnDetector()
