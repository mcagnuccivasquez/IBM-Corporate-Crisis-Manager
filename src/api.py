"""ACME Crisis Manager as an external agent for IBM watsonx Orchestrate (provider: external_chat).

    uvicorn src.api:app --port 8000          (local)
    ACME_SERVICE=api in the Docker image     (Railway: a second service from the same repo)

Orchestrate calls POST /chat/completions with the chat history and streams the answer back as
server-sent events (spec: watsonx-orchestrate-developer-toolkit/external_agent/spec.yaml):
- every pipeline step (A0 intent, A1 evidence, A2 impacts, risk engine, A3, A4, A5, PDF) is sent as
  a `thread.run.step.delta` tool call + tool response, so Orchestrate's chat shows the six agents
  working instead of one black box;
- the final answer (the same summary as the web app's chat, plus a link to the report PDF) is a
  `thread.message.delta`; the stream ends with `data: [DONE]`.

One Orchestrate thread = one case. The thread ID header (X-IBM-THREAD-ID) is mapped to a case ID in
cases/orchestrate_threads.json; without it, the case ID is read from earlier assistant messages.

Security: every call needs ORCHESTRATE_API_KEY (Authorization: Bearer … or X-API-Key); if the
variable is not set the endpoint refuses all calls, because each turn spends API money. Report
links carry an HMAC signature, so a PDF opens in the browser without exposing the other cases.
The system still only drafts and recommends (R18): nothing here sends anything anywhere.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from starlette.routing import Route

from src import pipeline
from src.llm import cases_dir

MODEL_NAME = "acme-crisis-manager"
POLL_S = 0.4
HEARTBEAT_S = 20  # a "still working" step every N seconds of silence (A3 can take a minute or more)
CASE_ID = re.compile(r"\bCASE-\d{3,}\b")
REPORT_FILE = re.compile(r"^report_v\d+\.pdf$")
_threads_lock = threading.Lock()

# What each pipeline step is called in Orchestrate's chain of thought (step name from run_turn).
STEP_TOOLS = {
    "A0 intent": ("A0_case_orchestrator", "Classifies the message: new info, action update, question, focus or close"),
    "A0 answer": ("A0_case_orchestrator", "Answers the question from the latest report version"),
    "A1 evidence": ("A1_evidence_analyst", "Registers sources, extracts and verifies claims"),
    "A2 impacts (3 in parallel)": ("A2_impact_assessors", "Reputational, economic and legal/regulatory assessors in parallel"),
    "risk engine": ("risk_engine", "Deterministic risk level: Severity x Likelihood, floors F1-F4 (code, no AI)"),
    "A3 actions": ("A3_action_planner", "Updates the action plan: owners, timing, priority, status"),
    "A4 critic": ("A4_critic_outlook", "Audits the draft against grounding rules and the 12 known traps; outlook"),
    "A4 critic (after revise)": ("A4_critic_outlook", "Checks the revised draft again"),
    "A5 report": ("A5_report_writer", "Writes the summaries and checks them"),
    "render PDF": ("A5_report_writer", "Renders the Crisis Management Report PDF"),
}


# ---------------------------------------------------------------------------
# Auth and signed report links
# ---------------------------------------------------------------------------

def _api_key() -> str:
    return os.environ.get("ORCHESTRATE_API_KEY", "")


def _authorised(request: Request) -> bool:
    key = _api_key()
    if not key:
        return False
    auth = request.headers.get("authorization", "")
    given = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
    return bool(given) and hmac.compare_digest(given, key)


def _sign(case_id: str, file: str) -> str:
    return hmac.new(_api_key().encode(), f"{case_id}/{file}".encode(), hashlib.sha256).hexdigest()[:32]


def _public_base(request: Request) -> str:
    if os.environ.get("ACME_PUBLIC_URL"):
        return os.environ["ACME_PUBLIC_URL"].rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}"


def report_link(request: Request, case_id: str, pdf_path: str | None) -> str | None:
    if not pdf_path:
        return None
    file = Path(pdf_path).name
    return f"{_public_base(request)}/reports/{case_id}/{file}?sig={_sign(case_id, file)}"


# ---------------------------------------------------------------------------
# Thread -> case
# ---------------------------------------------------------------------------

def _threads_path() -> Path:
    return cases_dir() / "orchestrate_threads.json"


def _load_threads() -> dict[str, str]:
    p = _threads_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def remember_thread(thread_id: str | None, case_id: str | None) -> None:
    if not thread_id or not case_id:
        return
    with _threads_lock:
        threads = _load_threads()
        if threads.get(thread_id) != case_id:
            threads[thread_id] = case_id
            p = _threads_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(threads, indent=2), encoding="utf-8")


def _text(content: Any) -> str:
    """Message content as text (a string in the spec; a list of parts in OpenAI's format)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def case_for(thread_id: str | None, messages: list[dict]) -> str | None:
    """The case this conversation is about: by thread ID, else the last CASE-xxx an earlier
    assistant message named. None = a new case. A case that no longer exists starts a new one."""
    case_id = _load_threads().get(thread_id) if thread_id else None
    if not case_id:
        for m in reversed(messages[:-1]):
            if m.get("role") == "assistant":
                found = CASE_ID.findall(_text(m.get("content")))
                if found:
                    case_id = found[-1]
                    break
    if case_id and not (cases_dir() / case_id).is_dir():
        return None
    return case_id


# ---------------------------------------------------------------------------
# One turn in a background thread
# ---------------------------------------------------------------------------

class Turn:
    """run_turn in a thread; the stream polls its steps. Never calls Starlette from the thread."""

    def __init__(self, text: str, case_id: str | None):
        self.text, self.case_id = text, case_id
        self.cancel = threading.Event()
        self.steps: list[str] = []
        self.result: pipeline.TurnResult | None = None
        self.started = time.monotonic()
        self.thread = threading.Thread(target=self._work, daemon=True, name=f"orchestrate-{case_id or 'new'}")

    def _work(self) -> None:
        try:
            res = run_turn(self.text, [], self.case_id, on_step=self.steps.append, cancel=self.cancel)
        except BaseException as e:  # noqa: BLE001 — run_turn never raises, but the stream must end
            res = pipeline.TurnResult(self.case_id, 0, False, [], "Sorry, the analysis failed. No new report version was saved.",
                                      error=f"{type(e).__name__}: {e}")
        if res.case_id:  # same chat history as the web app, so the case can be continued there
            pipeline.append_chat(res.case_id, {"role": "user", "content": self.text, "attachments": [], "via": "orchestrate"})
            pipeline.append_chat(res.case_id, {"role": "assistant", "content": res.reply, "version": res.version if res.new_version else None,
                                               "pdf_path": res.pdf_path, "error": res.error, "intents": res.intents, "via": "orchestrate"})
        self.result = res


def run_turn(text, attachments, case_id, *, on_step, cancel):
    """Seam for tests (monkeypatched there). ACME_API_STUBS=1 runs the free stub agents."""
    return pipeline.run_turn(text, attachments, case_id, on_step=on_step, cancel=cancel,
                             use_stubs=os.environ.get("ACME_API_STUBS") == "1")


def answer_text(request: Request, res: pipeline.TurnResult) -> str:
    if res.error:
        return f"{res.reply}\n\n(Step that failed: {res.error.split(':')[0]})"
    lines = []
    if res.case_id:
        lines.append(f"**{res.case_id}**")
    lines.append(res.reply)
    link = report_link(request, res.case_id, res.pdf_path) if res.new_version and res.case_id else None
    if link:
        lines.append(f"\n📄 [Download Crisis Management Report v{res.version} (PDF)]({link})")
    lines.append("\n_Decision support only: the system drafts and recommends; it sends no statements, notifications or recalls._")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# SSE events (spec: thread.run.step.delta / thread.message.delta, then [DONE])
# ---------------------------------------------------------------------------

def _event(obj: str, thread_id: str, delta: dict, prefix: str) -> str:
    payload = {"id": f"{prefix}-{uuid.uuid4().hex[:8]}", "object": obj, "thread_id": thread_id,
               "model": MODEL_NAME, "created": int(time.time()), "choices": [{"delta": {"role": "assistant", **delta}}]}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def step_call(thread_id: str, call_id: str, step: str) -> str:
    name, what = STEP_TOOLS.get(step, (step.replace(" ", "_"), step))
    if step.startswith("revise"):
        name, what = "A0_revise_loop", f"A4 found blocking issues: re-running {step[len('revise '):]} once"
    return _event("thread.run.step.delta", thread_id, {"step_details": {
        "type": "tool_calls", "tool_calls": [{"name": name, "args": {"step": step, "does": what}, "id": call_id}]}}, "step")


def step_done(thread_id: str, call_id: str, step: str, seconds: float) -> str:
    name = STEP_TOOLS.get(step, (step.replace(" ", "_"),))[0]
    if step.startswith("revise"):
        name = "A0_revise_loop"
    return _event("thread.run.step.delta", thread_id, {"step_details": {
        "type": "tool_response", "name": name, "tool_call_id": call_id, "content": f"done in {seconds:.0f} s"}}, "step")


def thinking(thread_id: str, text: str) -> str:
    return _event("thread.run.step.delta", thread_id, {"step_details": {"type": "thinking", "content": text}}, "step")


def message(thread_id: str, text: str) -> str:
    return _event("thread.message.delta", thread_id, {"content": text}, "run")


async def stream_turn(request: Request, turn: Turn, thread_id: str):
    turn.thread.start()
    shown, open_call, call_started, last_event = 0, None, 0.0, time.monotonic()
    yield thinking(thread_id, "ACME Crisis Manager: six agents assess the case (A0 → A1 → A2a/b/c → risk engine → A3 → A4 → A5). "
                              "A new report version takes about 2–5 minutes.")
    try:
        while True:
            done = turn.result is not None  # read before the steps, so the last steps are never skipped
            if not done and await request.is_disconnected():  # user left: stop the agents, no more API cost
                turn.cancel.set()
                return
            new = turn.steps[shown:]
            shown += len(new)
            for step in new:
                now = time.monotonic()
                if open_call:
                    yield step_done(thread_id, open_call[0], open_call[1], now - call_started)
                open_call, call_started = (f"call-{uuid.uuid4().hex[:8]}", step), now
                yield step_call(thread_id, open_call[0], step)
                last_event = now
            if done:
                break
            if time.monotonic() - last_event > HEARTBEAT_S:
                current = turn.steps[-1] if turn.steps else "starting"
                yield thinking(thread_id, f"Still working: {current} ({int(time.monotonic() - turn.started)} s so far)")
                last_event = time.monotonic()
            await asyncio.sleep(POLL_S)
        if open_call:
            yield step_done(thread_id, open_call[0], open_call[1], time.monotonic() - call_started)
        remember_thread(thread_id, turn.result.case_id)
        yield message(thread_id, answer_text(request, turn.result))
        yield "data: [DONE]\n\n"
    except asyncio.CancelledError:  # connection closed by the server or the client
        turn.cancel.set()
        raise


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

async def chat_completions(request: Request):
    if not _api_key():
        return JSONResponse({"error": "ORCHESTRATE_API_KEY is not set on the server"}, status_code=503)
    if not _authorised(request):
        return JSONResponse({"error": "unauthorised"}, status_code=401)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "body must be JSON"}, status_code=400)
    messages = body.get("messages") or []
    if not isinstance(messages, list) or not messages:
        return JSONResponse({"error": "messages is required"}, status_code=400)
    user_msgs = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"]
    text = _text(user_msgs[-1].get("content")).strip() if user_msgs else ""
    if not text:
        return JSONResponse({"error": "no user message"}, status_code=400)

    thread_id = request.headers.get("x-ibm-thread-id") or (body.get("extra_body") or {}).get("thread_id") or str(uuid.uuid4())
    turn = Turn(text, case_for(thread_id, messages))

    if body.get("stream", True):
        return StreamingResponse(stream_turn(request, turn, thread_id), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    turn.thread.start()  # non-streaming call: wait for the result (can take minutes)
    while turn.result is None:
        if await request.is_disconnected():
            turn.cancel.set()
            return PlainTextResponse("client disconnected", status_code=499)
        await asyncio.sleep(POLL_S)
    remember_thread(thread_id, turn.result.case_id)
    return JSONResponse({"id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "object": "chat.completion", "created": int(time.time()),
                         "model": MODEL_NAME, "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": answer_text(request, turn.result)}}]})


async def report(request: Request):
    case_id, file = request.path_params["case_id"], request.path_params["file"]
    if not (CASE_ID.fullmatch(case_id) and REPORT_FILE.match(file) and _api_key()):
        return PlainTextResponse("not found", status_code=404)
    if not hmac.compare_digest(request.query_params.get("sig", ""), _sign(case_id, file)):
        return PlainTextResponse("forbidden", status_code=403)
    path = cases_dir() / case_id / file
    if not path.is_file():
        return PlainTextResponse("not found", status_code=404)
    return FileResponse(path, media_type="application/pdf", filename=f"{case_id}_{file}")


async def health(_request: Request):
    return PlainTextResponse("ok")


app = Starlette(routes=[
    Route("/chat/completions", chat_completions, methods=["POST"]),
    Route("/v1/chat/completions", chat_completions, methods=["POST"]),
    Route("/reports/{case_id}/{file}", report, methods=["GET"]),
    Route("/health", health),
    Route("/_stcore/health", health),  # railway.json's health check path is shared with the web app
])
