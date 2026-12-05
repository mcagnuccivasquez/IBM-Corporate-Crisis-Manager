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
