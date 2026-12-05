# Session · 2026-12-05 · Matteo · llm-stream-retry

| Field | Value |
|---|---|
| Who | Matteo (A0 owner) |
| Start → end | 13:50 → … |
| Tool / LLM | Claude Code (Opus 5.5) |
| Working on | A0 foundations: `src/llm.py` |
| Branch | matteo/llm-stream-retry |
| Goal | Retry a Claude call when the connection drops while the answer is streaming, instead of failing the whole turn |

## Log
- 13:50 · Session start: main up to date (PR #19); no new branches or PRs from Serdar or Giacomo since 5 Dec 02:10. Context: on 24 Nov A3's validation retry died mid-stream after 46 s (`APITimeoutError: Request timed out or interrupted`), so the turn failed and no version was saved; the SDK's own retries don't cover a drop mid-stream
- 13:54 · `src/llm.py`: `call_structured` now reads the stream event by event; if the connection drops or the server sends an error event after the first event (APIConnectionError/APITimeoutError, any 5xx incl. OverloadedError, or an `overloaded_error`/`api_error` event inside a 200 stream), it re-sends the same request up to `STREAM_RECONNECTS=2` more times (waits 3 s, then 6 s). Errors before the first event are left to the SDK's own retries (max_retries=4), non-transient errors are raised at once. Each try is a trace.jsonl row (`mid_stream`, `reconnect`). Works for the validation retry too. Stream objects without `__iter__` (teammates' test fakes) still use `get_final_message()` directly. +6 tests (StreamingClient fake); pytest 381 passed; one live Haiku call through the new path OK ($0.001)
- 14:09 · PR #20 merged by Matteo; local main updated (branch auto-deleted on GitHub). App restarted on localhost:8501 with all agents real (`ACME_STUB_AGENTS` empty); Matteo starts manual testing of the scenarios with inputs as PDF, plain text and images
- 14:29 · Railway deploy (Matteo: Hobby plan, project created from the GitHub repo; no login screen wanted). First build failed: Railpack found no root entry point (`src/app.py`) and would also lack Chromium for the PDF. Added `Dockerfile` (python:3.13-slim + `playwright install --with-deps chromium`, listens on 0.0.0.0:$PORT, `ACME_CASES_DIR=/data/cases`), `.dockerignore` (no .env, cases, .venv, .git, tests, docs, sessions), `railway.json` (DOCKERFILE builder, health check /_stcore/health), README deploy section, PROJECT.md D-018, requirements streamlit>=1.67. Branch `matteo/railway-deploy`. Not built locally (Docker Desktop not running)
- 14:51 · PR #22 merged; Railway build failed at `playwright install --with-deps chromium` (exit 127: Playwright's bundled Node needs `libatomic.so.1`, missing in python:3.13-slim; Railway's diagnosis). Dockerfile: `apt-get install libatomic1` before the Playwright step (branch `matteo/railway-libatomic`). Note: pymupdf now pulls onnxruntime/networkx/psutil (heavy, but installs fine). Tried to verify locally: started Docker Desktop, engine not ready after 4 min, not built
- 15:35 · PR #23 merged; Railway build green. Public URL https://ibm-corporate-crisis-manager-production.up.railway.app/ — health 200, Home/Workflow/Team/Crisis Manager render in headless Chromium with no page errors; case list empty (fresh volume). Not yet verified on Railway: a report turn + PDF render (Chromium) and that cases survive a redeploy (volume at /data)
- 15:43 · First stub turn on Railway (Matteo) failed at A1: `FileNotFoundError /app/tests/fixtures/stubs/a1.json` — `.dockerignore` excluded `tests/`, but `src/agents/stubs.py` reads its fixtures at runtime. Fix: `tests/*` + `!tests/fixtures/`; guard test in test_app.py (branch `matteo/docker-stub-fixtures`). Real agents were not affected

## Summary

## Done
- 

## Not done / blockers
- 

## Next steps (for whoever picks this up)
- 

## Files touched
- 

## Needs director review
- 
