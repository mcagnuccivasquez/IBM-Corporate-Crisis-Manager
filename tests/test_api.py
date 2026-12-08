"""watsonx Orchestrate endpoint (src/api.py): auth, the SSE protocol, thread -> case, report links.
No API cost: a fake run_turn, and one end-to-end run with the stub agents."""

import json
import time

import pytest
from starlette.testclient import TestClient

from src import api, pipeline

KEY = "test-key-123"
AUTH = {"Authorization": f"Bearer {KEY}"}
STEPS = ["A0 intent", "A1 evidence", "A2 impacts (3 in parallel)", "risk engine", "A3 actions", "A4 critic", "A5 report", "render PDF"]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATE_API_KEY", KEY)
    monkeypatch.setattr(api, "POLL_S", 0.01)
    return tmp_path


class FakeRun:
    """Stands in for pipeline.run_turn: emits the usual steps and writes a fake PDF."""

    def __init__(self, tmp):
        self.tmp, self.calls = tmp, []

    def __call__(self, text, attachments, case_id, *, on_step, cancel):
        self.calls.append(case_id)
        for s in STEPS:
            on_step(s)
        cid = case_id or "CASE-001"
        (self.tmp / cid).mkdir(exist_ok=True)
        version = len([c for c in self.calls if (c or "CASE-001") == cid])
        pdf = self.tmp / cid / f"report_v{version}.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        return pipeline.TurnResult(cid, version, True, ["NEW_INFO"], f"**Report v{version}** · Risk: **High**",
                                   pdf_path=str(pdf))


@pytest.fixture
def fake(env, monkeypatch):
    f = FakeRun(env)
    monkeypatch.setattr(api, "run_turn", f)
    return f


def _events(client, messages, headers=None):
    with client.stream("POST", "/chat/completions", json={"model": "x", "messages": messages, "stream": True},
                       headers={**AUTH, **(headers or {})}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        lines = [ln for ln in r.iter_lines() if ln.startswith("data: ")]
    assert lines[-1] == "data: [DONE]"
    return [json.loads(ln[6:]) for ln in lines[:-1]]


def test_refuses_without_a_server_key_or_with_a_wrong_one(monkeypatch):
    client = TestClient(api.app)
    body = {"model": "x", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/chat/completions", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    monkeypatch.delenv("ORCHESTRATE_API_KEY")
    assert client.post("/chat/completions", json=body, headers=AUTH).status_code == 503


def test_stream_shows_each_agent_then_the_answer_and_done(fake):
    events = _events(TestClient(api.app), [{"role": "user", "content": "A post says a PCX-100 smoked"}])
    assert events[0]["object"] == "thread.run.step.delta" and events[0]["choices"][0]["delta"]["step_details"]["type"] == "thinking"
    steps = [e["choices"][0]["delta"]["step_details"] for e in events if e["object"] == "thread.run.step.delta"][1:]
    calls = [s for s in steps if s["type"] == "tool_calls"]
    responses = [s for s in steps if s["type"] == "tool_response"]
    assert [c["tool_calls"][0]["name"] for c in calls][:3] == ["A0_case_orchestrator", "A1_evidence_analyst", "A2_impact_assessors"]
    assert len(calls) == len(STEPS) == len(responses)
    assert [c["tool_calls"][0]["id"] for c in calls] == [r["tool_call_id"] for r in responses]  # Orchestrate pairs them
    final = events[-1]
    assert final["object"] == "thread.message.delta"
    text = final["choices"][0]["delta"]["content"]
    assert "CASE-001" in text and "/reports/CASE-001/report_v1.pdf?sig=" in text and "drafts and recommends" in text
    assert all({"id", "object", "thread_id", "model", "created", "choices"} <= e.keys() for e in events)


def test_x_api_key_header_is_accepted(fake):
    r = TestClient(api.app).post("/chat/completions", headers={"X-API-Key": KEY},
                                 json={"model": "x", "messages": [{"role": "user", "content": "hi"}], "stream": False})
    assert r.status_code == 200


def test_same_thread_continues_the_same_case(fake):
    client = TestClient(api.app)
    msgs = [{"role": "user", "content": "turn one"}]
    _events(client, msgs, {"X-IBM-THREAD-ID": "thread-A"})
    _events(client, msgs + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "turn two"}], {"X-IBM-THREAD-ID": "thread-A"})
    _events(client, [{"role": "user", "content": "other thread"}], {"X-IBM-THREAD-ID": "thread-B"})
    assert fake.calls == [None, "CASE-001", None]


def test_without_a_thread_id_the_case_comes_from_the_history(fake, env):
    (env / "CASE-007").mkdir()
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "**CASE-007**\nReport v1"}, {"role": "user", "content": "b"}]
    _events(TestClient(api.app), history)
    assert fake.calls == ["CASE-007"]


def test_non_streaming_returns_a_chat_completion(fake):
    r = TestClient(api.app).post("/chat/completions", headers=AUTH,
                                 json={"model": "x", "messages": [{"role": "user", "content": "hi"}], "stream": False})
    body = r.json()
    assert body["object"] == "chat.completion" and body["choices"][0]["finish_reason"] == "stop"
    assert "CASE-001" in body["choices"][0]["message"]["content"]


def test_report_link_needs_its_signature(fake, env):
    client = TestClient(api.app)
    text = _events(client, [{"role": "user", "content": "x"}])[-1]["choices"][0]["delta"]["content"]
    link = text[text.index("/reports/"):text.index(")", text.index("/reports/"))]
    ok = client.get(link)
    assert ok.status_code == 200 and ok.content.startswith(b"%PDF")
    assert client.get(link.split("?")[0] + "?sig=0000").status_code == 403
    assert client.get("/reports/CASE-001/state_v1.json?sig=x").status_code == 404  # only report PDFs
    assert client.get("/reports/..%2Fsecrets/report_v1.pdf?sig=x").status_code == 404


def test_bad_requests():
    client = TestClient(api.app)
    assert client.post("/chat/completions", headers=AUTH, json={"model": "x", "messages": []}).status_code == 400
    assert client.post("/chat/completions", headers=AUTH, json={"model": "x", "messages": [{"role": "system", "content": "s"}]}).status_code == 400
    assert client.get("/_stcore/health").text == "ok"  # railway.json health check path


def test_end_to_end_with_stub_agents(env, monkeypatch):
    """Real pipeline with the free stub agents: a version, its PDF and the chat history are saved."""
    monkeypatch.setenv("ACME_API_STUBS", "1")
    events = _events(TestClient(api.app), [{"role": "user", "content": "Customers in Germany report PCX-100 chargers getting hot"}],
                     {"X-IBM-THREAD-ID": "t-e2e"})
    assert "Report v1" in events[-1]["choices"][0]["delta"]["content"]
    assert (env / "CASE-001" / "state_v1.json").exists() and (env / "CASE-001" / "report_v1.pdf").exists()
    assert [m["role"] for m in pipeline.load_chat("CASE-001")] == ["user", "assistant"]
    assert json.loads((env / "orchestrate_threads.json").read_text()) == {"t-e2e": "CASE-001"}


def test_steps_are_not_lost_when_the_run_finishes_between_two_polls(fake, monkeypatch):
    """Local stub run: the turn finished inside one poll interval and only A0 was shown."""
    monkeypatch.setattr(api, "POLL_S", 0.5)

    def quick(text, attachments, case_id, *, on_step, cancel):
        on_step(STEPS[0])
        time.sleep(0.1)  # the stream polls once here, then the rest happens before its next poll
        for s in STEPS[1:]:
            on_step(s)
        return pipeline.TurnResult("CASE-001", 1, False, ["QUESTION"], "answer")

    monkeypatch.setattr(api, "run_turn", quick)
    events = _events(TestClient(api.app), [{"role": "user", "content": "x"}])
    calls = [e for e in events if e["object"] == "thread.run.step.delta"
             and e["choices"][0]["delta"]["step_details"]["type"] == "tool_calls"]
    assert len(calls) == len(STEPS)
