"""llm.py with a fake Anthropic client: no network, no API key, no cost."""

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, Field

from src import llm
from src.contracts import DomainImpact


class Out(BaseModel):
    summary: str
    source_ids: list[str] = Field(min_length=1)


def _response(text: str, stop_reason: str = "end_turn", model: str = "claude-opus-5-5"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        model=model,
        _request_id="req_test",
        usage=SimpleNamespace(input_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=6000, output_tokens=50),
    )


class FakeClient:
    """Mimics client.beta.messages.stream(...) -> context manager -> get_final_message()."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        # snapshot messages: llm.py appends to the same list on retry
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        response = self.responses.pop(0)

        class _Ctx:
            def __enter__(self_inner):
                return SimpleNamespace(get_final_message=lambda: response)

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    monkeypatch.setenv("ACME_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("ACME_MODEL_LIGHT", "claude-haiku-5-5")
    return tmp_path


def _trace(tmp_cases, case_id="CASE-001"):
    lines = (tmp_cases / case_id / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


GOOD = json.dumps({"summary": "ok", "source_ids": ["KB-01"]})
BAD = json.dumps({"summary": "ok", "source_ids": []})


def test_success_request_shape_and_trace(tmp_cases):
    client = FakeClient(_response(GOOD))
    out = llm.call_structured("A1", "Agent prompt", "state...", Out, "high", case_id="CASE-001", client=client)
    assert out == Out(summary="ok", source_ids=["KB-01"])

    req = client.calls[0]
    assert req["model"] == "claude-sonnet-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"]["effort"] == "high"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["fallbacks"] == "default" and req["betas"] == [llm.FALLBACK_BETA]
    # cache layout: [rules + KB] then [agent prompt], both cached; volatile content in messages
    kb_block, agent_block = req["system"]
    assert '<document source_id="KB-13">' in kb_block["text"] and kb_block["cache_control"]
    assert agent_block == {"type": "text", "text": "Agent prompt", "cache_control": {"type": "ephemeral"}}
    assert req["messages"] == [{"role": "user", "content": "state..."}]

    (rec,) = _trace(tmp_cases)
    assert rec["agent"] == "A1" and rec["ok"] is True
    assert rec["cache_read_input_tokens"] == 6000 and rec["cost_usd"] > 0


def test_light_agents_use_haiku_without_fallback():
    client = FakeClient(_response(GOOD, model="claude-haiku-5-5"), _response(GOOD))
    llm.call_structured("A0-intent", "p", "x", Out, "low", client=client)
    llm.call_structured("A5", "p", "x", Out, "low", client=client, model="claude-sonnet-5-5")  # explicit override
    haiku, sonnet = client.calls
    assert haiku["model"] == "claude-haiku-5-5" and "fallbacks" not in haiku and "betas" not in haiku
    assert sonnet["model"] == "claude-sonnet-5-5" and sonnet["fallbacks"] == "default"


def test_kb_prefix_identical_across_agents():
    c1, c2 = FakeClient(_response(GOOD)), FakeClient(_response(GOOD))
    llm.call_structured("A1", "prompt one", "x", Out, "high", client=c1)
    llm.call_structured("A4", "prompt two", "y", Out, "low", client=c2)
    assert c1.calls[0]["system"][0] == c2.calls[0]["system"][0]


def test_validation_error_retries_once_with_feedback(tmp_cases):
    client = FakeClient(_response(BAD), _response(GOOD))
    out = llm.call_structured("A3", "p", "x", Out, case_id="CASE-001", client=client)
    assert out.source_ids == ["KB-01"]
    retry_msgs = client.calls[1]["messages"]
    assert retry_msgs[1]["role"] == "assistant"
    assert len(retry_msgs[1]["content"]) == 2  # thinking block passed back unchanged
    assert "source_ids" in retry_msgs[2]["content"]
    assert [r["ok"] for r in _trace(tmp_cases)] == [False, True]


def test_still_invalid_after_retry_raises_clear_error():
    client = FakeClient(_response(BAD), _response(BAD))
    with pytest.raises(llm.LLMOutputError) as exc:
        llm.call_structured("A3", "p", "x", Out, client=client)
    assert "source_ids" in str(exc.value) and exc.value.raw_text == BAD
    assert len(client.calls) == 2


def test_contract_validators_trigger_retry():
    bad = {"severity": 3, "likelihood": 2, "score": 9, "severity_reason": "s", "likelihood_reason": "l", "evidence_confidence": "low"}
    good = {**bad, "score": 6}
    client = FakeClient(_response(json.dumps(bad)), _response(json.dumps(good)))
    out = llm.call_structured("A2a", "p", "x", DomainImpact, client=client)
    assert out.score == 6 and len(client.calls) == 2


def test_check_callback_problems_trigger_retry():
    client = FakeClient(_response(json.dumps({"summary": "s", "source_ids": ["KB-99"]})), _response(GOOD))
    check = lambda o: [f"unknown source {i}" for i in o.source_ids if i == "KB-99"]  # noqa: E731
    out = llm.call_structured("A1", "p", "x", Out, check=check, client=client)
    assert out.source_ids == ["KB-01"]
    assert "KB-99" in client.calls[1]["messages"][2]["content"]


def test_refusal_is_not_retried(tmp_cases):
    client = FakeClient(_response("", stop_reason="refusal"))
    with pytest.raises(llm.LLMRefusal, match="cyber"):
        llm.call_structured("A1", "p", "x", Out, case_id="CASE-001", client=client)
    assert len(client.calls) == 1
    assert _trace(tmp_cases)[0]["error"].startswith("refusal")


def test_max_tokens_raises_truncated():
    client = FakeClient(_response('{"summary": "cut', stop_reason="max_tokens"))
    with pytest.raises(llm.LLMTruncated):
        llm.call_structured("A5", "p", "x", Out, client=client)


def test_file_block_types(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "b.png").write_bytes(b"\x89PNG")
    (tmp_path / "c.txt").write_text("hello", encoding="utf-8")
    assert llm.file_block(tmp_path / "a.pdf")["type"] == "document"
    assert llm.file_block(tmp_path / "b.png")["source"]["media_type"] == "image/png"
    assert "hello" in llm.file_block(tmp_path / "c.txt")["text"]


def test_cost_estimate_uses_cache_prices():
    usage = SimpleNamespace(input_tokens=1_000_000, cache_creation_input_tokens=0, cache_read_input_tokens=1_000_000, output_tokens=0)
    assert llm.estimate_cost("claude-opus-5-5", usage) == pytest.approx(4.20)
    assert llm.estimate_cost("unknown-model", usage) is None


# ---------------------------------------------------------------------------
# Connection drops while the answer is streaming (SDK retries don't cover these)
# ---------------------------------------------------------------------------

import anthropic  # noqa: E402
import httpx2  # noqa: E402

_REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
_GOOD = json.dumps({"summary": "ok", "source_ids": ["U-01"]})


def _timeout():
    return anthropic.APITimeoutError(request=_REQ)


def _stream_error(error_type: str):
    """An error event inside a 200 stream, as the SDK raises it."""
    body = {"type": "error", "error": {"type": error_type, "message": "x"}}
    return anthropic.APIStatusError(str(body), response=httpx2.Response(200, request=_REQ), body=body)


class StreamingClient:
    """Like FakeClient, but the stream yields events; each plan item is a response or an
    (exception, events_before_error) pair. events_before_error=0 = failed before streaming."""

    def __init__(self, *plan):
        self.plan = list(plan)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        item = self.plan.pop(0)

        class _Stream:
            def __iter__(self_inner):
                if isinstance(item, tuple):
                    exc, n = item
                    yield from range(n)
                    raise exc
                yield from range(3)

            def get_final_message(self_inner):
                return item

        class _Ctx:
            def __enter__(self_inner):
                if isinstance(item, tuple) and item[1] == 0:
                    raise item[0]
                return _Stream()

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(llm, "RECONNECT_DELAY_S", 0)


def test_drop_mid_stream_is_retried_and_logged(tmp_cases, no_wait):
    client = StreamingClient((_timeout(), 5), _response(_GOOD))
    out = llm.call_structured("A3", "p", "x", Out, case_id="CASE-001", client=client)
    assert out.summary == "ok" and len(client.calls) == 2
    assert client.calls[0]["messages"] == client.calls[1]["messages"]  # same request re-sent
    rows = _trace(tmp_cases)
    assert rows[0]["ok"] is False and rows[0]["mid_stream"] is True and "APITimeoutError" in rows[0]["error"]
    assert rows[1]["ok"] is True and rows[1]["reconnect"] == 1


def test_overloaded_event_mid_stream_is_retried(no_wait):
    client = StreamingClient((_stream_error("overloaded_error"), 2), _response(_GOOD))
    assert llm.call_structured("A3", "p", "x", Out, client=client).summary == "ok"
    assert len(client.calls) == 2


def test_gives_up_after_the_reconnects(no_wait):
    client = StreamingClient(*[(_timeout(), 4)] * (llm.STREAM_RECONNECTS + 1))
    with pytest.raises(llm.LLMError, match=r"mid-stream \(3 tries\)"):
        llm.call_structured("A3", "p", "x", Out, client=client)
    assert len(client.calls) == llm.STREAM_RECONNECTS + 1


def test_error_before_streaming_is_left_to_the_sdk(no_wait):
    """Before the first event the SDK has already retried (max_retries): no extra loop here."""
    client = StreamingClient((_timeout(), 0), _response(_GOOD))
    with pytest.raises(llm.LLMError, match="after SDK retries"):
        llm.call_structured("A3", "p", "x", Out, client=client)
    assert len(client.calls) == 1


def test_non_transient_error_mid_stream_is_not_retried(no_wait):
    client = StreamingClient((_stream_error("invalid_request_error"), 3), _response(_GOOD))
    with pytest.raises(llm.LLMError):
        llm.call_structured("A3", "p", "x", Out, client=client)
    assert len(client.calls) == 1


def test_reconnect_works_on_the_validation_retry_too(no_wait):
    """A drop during the second (validation) attempt re-sends that attempt, history included."""
    client = StreamingClient(_response("{not json"), (_timeout(), 2), _response(_GOOD))
    assert llm.call_structured("A3", "p", "x", Out, client=client).summary == "ok"
    assert len(client.calls) == 3 and client.calls[1]["messages"] == client.calls[2]["messages"]
    assert len(client.calls[2]["messages"]) == 3  # user, assistant (bad JSON), correction request


# ---------------------------------------------------------------------------
# Stop button: the call ends on the next streamed event, before the final message
# ---------------------------------------------------------------------------

class _StopAfter:
    """A stream that sets the Stop signal after its 2nd event and counts what it yielded."""

    def __init__(self, event):
        self.event, self.seen, self.closed = event, 0, False
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        outer = self

        class _Stream:
            def __iter__(self_inner):
                for i in range(1000):
                    outer.seen += 1
                    if i == 1:
                        outer.event.set()
                    yield i

            def get_final_message(self_inner):
                raise AssertionError("a stopped call must not read the final message")

        class _Ctx:
            def __enter__(self_inner):
                return _Stream()

            def __exit__(self_inner, *exc):
                outer.closed = True
                return False

        return _Ctx()


def test_stop_ends_a_streaming_call_at_once():
    import threading
    event = threading.Event()
    client = _StopAfter(event)
    token = llm.CANCEL.set(event)
    try:
        with pytest.raises(llm.TurnCancelled):
            llm.call_structured("A3", "p", "x", Out, client=client)
    finally:
        llm.CANCEL.reset(token)
    assert client.seen == 2 and client.closed  # stopped on the event after the signal; connection closed


def test_stop_before_a_call_sends_nothing():
    import threading
    event = threading.Event()
    event.set()
    client = FakeClient(_response(GOOD))
    token = llm.CANCEL.set(event)
    try:
        with pytest.raises(llm.TurnCancelled):
            llm.call_structured("A3", "p", "x", Out, client=client)
    finally:
        llm.CANCEL.reset(token)
    assert client.calls == []


def test_stop_is_not_an_ordinary_exception():
    """Agents fall back on `except Exception`; that must not swallow a Stop."""
    assert not issubclass(llm.TurnCancelled, Exception)
