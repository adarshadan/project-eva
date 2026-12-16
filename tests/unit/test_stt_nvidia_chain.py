"""NVIDIA recognition: a retired model is dropped and the next model is tried at once, instead of every phrase
falling back to Google (2026-12-16: canary-1b answered NOT_FOUND to every call)."""
import pytest

import config
import stt_nvidia


class NotFound(Exception):
    class _C:
        name = "NOT_FOUND"

    def code(self):
        return self._C()


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(config, "STT_BACKEND", "nvidia")
    monkeypatch.setattr(config, "STT_NVIDIA_MODEL", "canary-1b")
    monkeypatch.setattr(config, "STT_NVIDIA_FALLBACK_MODELS", ("parakeet-tdt-0.6b-v2", "whisper-large-v3"))
    monkeypatch.setattr(stt_nvidia, "_state", {"service": None, "model": None, "resting_until": 0.0, "gone": set()})


def test_a_retired_model_hands_over_to_the_next_at_once(fresh):
    asked = []

    def rec(model, wav, clock):
        asked.append(model)
        if model == "canary-1b":
            raise NotFound()
        return "open the calculator"
    assert stt_nvidia.transcribe(b"x", clock=lambda: 10.0, recognise=rec) == "open the calculator"
    assert asked == ["canary-1b", "parakeet-tdt-0.6b-v2"]
    assert stt_nvidia._state["resting_until"] == 0.0, "a retired model is not a reason to rest the service"
    asked.clear()
    stt_nvidia.transcribe(b"x", clock=lambda: 11.0, recognise=rec)
    assert asked == ["parakeet-tdt-0.6b-v2"], "the retired model is not tried again"


def test_a_grpc_message_saying_not_found_counts_as_retired():
    assert stt_nvidia.retired(RuntimeError('details = "... code = NotFound desc = Function \'x\' ..."'))
    assert not stt_nvidia.retired(RuntimeError("deadline exceeded"))


def test_any_other_failure_rests_and_falls_back(fresh):
    def rec(model, wav, clock):
        raise RuntimeError("unavailable")
    assert stt_nvidia.transcribe(b"x", clock=lambda: 100.0, recognise=rec) is None
    assert stt_nvidia._state["resting_until"] >= 160.0
    assert stt_nvidia.transcribe(b"x", clock=lambda: 120.0, recognise=rec) is None


def test_all_models_gone_falls_back(fresh):
    def rec(model, wav, clock):
        raise NotFound()
    assert stt_nvidia.transcribe(b"x", clock=lambda: 1.0, recognise=rec) is None
    assert stt_nvidia.chain() == []


def test_the_configured_model_is_served():
    assert config.STT_NVIDIA_MODEL in stt_nvidia.MODELS and config.STT_NVIDIA_MODEL != "canary-1b"
