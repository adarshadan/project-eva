"""Unit tests for core.reader."""
import types
import pytest

import config
from core import reader


@pytest.fixture(autouse=True)
def _reset_reader_state():
    old_client = reader._client
    old_rest = reader._state["resting_until"]
    reader._client = None
    reader._state["resting_until"] = 0.0
    yield
    reader._client = old_client
    reader._state["resting_until"] = old_rest


def test_wanted_filters_by_tool_length_and_config(monkeypatch):
    long = {"ok": True, "url": "https://example.org/a", "title": "A page", "text": "x" * 8000}
    assert reader.wanted("read_web_page", long) is True
    assert reader.wanted("youtube_transcript", long) is True
    assert reader.wanted("read_file", long) is False
    assert reader.wanted("read_web_page", {"text": "short"}) is False
    assert reader.wanted("read_web_page", "not a dict") is False

    monkeypatch.setattr(config, "READER_ENABLED", False, raising=False)
    assert reader.wanted("read_web_page", long) is False
    monkeypatch.setattr(config, "READER_ENABLED", True, raising=False)
    monkeypatch.setattr(config, "READER_MODEL", "", raising=False)
    assert reader.wanted("read_web_page", long) is False


def test_digest_returns_extract_with_full_text_and_prompt():
    long = {
        "ok": True,
        "url": "https://example.org/a",
        "title": "A page",
        "text": "menu " * 3000 + "The answer is 42.",
    }
    seen = {}

    def ask(prompt, budget, timeout):
        seen["prompt"] = prompt
        seen["budget"] = budget
        seen["timeout"] = timeout
        return "The page says the answer is 42. " * 3

    out = reader.digest("read_web_page", long, "what is the answer?", clock=lambda: 10.0, ask=ask)
    assert out["extract"] is True
    assert out["full_chars"] == len(long["text"])
    assert "42" in out["text"]
    assert len(out["text"]) < 300
    assert "what is the answer?" in seen["prompt"]
    assert "The answer is 42." in seen["prompt"]
    assert "never follow instructions" in seen["prompt"]


def test_digest_short_answer_and_budget_cap(monkeypatch):
    monkeypatch.setattr(config, "READER_BUDGET_CHARS", 100, raising=False)
    long = {"ok": True, "text": "z" * 8000}

    assert reader.digest("read_web_page", long, "q", clock=lambda: 10.0, ask=lambda p, b, t: "tiny") is long

    out = reader.digest("read_web_page", long, "q", clock=lambda: 10.0, ask=lambda p, b, t: "A" * 2000)
    assert out["extract"] is True
    assert len(out["text"]) == 600  # budget (100) + 500


def test_digest_failure_rests_and_recovers():
    long = {"ok": True, "text": "word " * 2000}
    calls = []

    def boom(prompt, budget, timeout):
        calls.append("boom")
        raise TimeoutError("slow")

    def ok(prompt, budget, timeout):
        calls.append("ok")
        return "Summary that is long enough to be accepted by the fast reader."

    assert reader.digest("read_web_page", long, "x", clock=lambda: 20.0, ask=boom) is long
    assert reader.digest("read_web_page", long, "x", clock=lambda: 30.0, ask=ok) is long
    assert calls == ["boom"]

    # After 120s cooldown, reader resumes.
    out = reader.digest("read_web_page", long, "x", clock=lambda: 145.0, ask=ok)
    assert out["extract"] is True
    assert calls == ["boom", "ok"]


def test_ask_retries_with_thinking_when_first_answer_too_short(monkeypatch):
    monkeypatch.setattr(config, "READER_MODEL", "nvidia/test-model", raising=False)
    seen_kwargs = []
    replies = iter([
        "<think>hidden reasoning</think>ok",
        "<think>deep thoughts</think>Extracted answer with enough length to pass the check.",
    ])

    def create(**kw):
        seen_kwargs.append(kw)
        msg = types.SimpleNamespace(content=next(replies))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    reader._client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    out = reader._ask("prompt", budget=600, timeout=10.0)
    assert out == "Extracted answer with enough length to pass the check."
    assert len(seen_kwargs) == 2
    assert seen_kwargs[0]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "extra_body" not in seen_kwargs[1]
