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
- 15:49 · PR #24 merged (stub fixtures in image); local main updated. Reviewed Serdar's PR #21 (A3 multi-turn + A5 PDF redesign): only his files + requirements/STATUS, no conflicts; temp merge with main: 455 passed, 2 skipped (opt-in live A3 tests, ACME_LIVE_TESTS=1). A3: status transition table, near-duplicate detection, 5–7 action warning, progress-without-status-change warning, keeps previous plan + warning on LLMError. Free S1 turns 1–4 (stubs + real renderer): v1–v4 PDFs + HTML copies, turn 4 CLOSE → 'Case closed' box; page 1 briefing full. Director items: report section numbering differs from PROJECT §7; playwright>=1.49; report_vN.html; A3 graceful failure
- 16:01 · PR #21 merged by Matteo; local main updated (455 passed, 2 skipped), local app restarted with the new A3/A5. D-019 (Matteo): PROJECT.md §7 now matches the A5 PDF (page-1 briefing; Outlook at the end of 6; 7 = Changes; 8 = Open questions; 9 = Closure) + §12 row; Serdar's A5 spec already uses these numbers (branch `matteo/d019-report-structure`)
- 16:40 · Gap found: A3 (`_this_turn_sources`) only accepts result evidence with `Source.added_in_version == state.version`, but nothing in code set that field (A1's model filled it). A0 safety net: `merge_a1` now sets it (new source = this version, existing = first version), test `test_merge_sets_added_in_version_not_a1` (fails without the fix); 456 passed, 2 skipped (branch `matteo/added-in-version`). A1-side fix (`_stamp_source_versions` in `a1_evidence.py` + test) written and tested here but NOT committed: sent to Giacomo (A1 owner) as a patch to apply in his own branch, so it's his commit and avoids conflicts with his ongoing A1 work
- 12-07 · Giacomo's computer is down; at his request Matteo commits the A1 patch for him (edited file owned by Giacomo: `src/agents/a1_evidence.py` + `tests/test_a1_evidence.py`; Giacomo approved). Branch `matteo/a1-added-in-version`; 457 passed, 2 skipped
- 12-07 · Giacomo has pushed nothing since 22 Nov and has no pending fixes; with his OK, Matteo does the 5 A1 items for the S1 v1→v4 run (same branch, credited "on behalf of Giacomo"). Code (`a1_evidence.py` `_post_process`): short codes PCX-100/DE/IT/FR, new uploads get their exact attachment path (attachments listed in the context block), cited KB files registered from the registry. Prompt (`a1_evidence.md`): one source per distinct piece of new info (text turns too), update existing claims with full history instead of duplicating, close answered open questions, T4 ticket-count rule, short codes. +6 tests; 463 passed, 2 skipped. Live S1 v1→v4 run next
- 12-07 · PR #27 merged; Railway redeployed on #27 (auto-deploy had stopped at #21; deployed via "Deploy Latest Commit"). Live S1 v1→v4, all agents real: CASE-007, $3.83 / 54 calls (turn 4 re-run after a session restart cut it). Risk High(F1) → Critical(F2) → Critical → Critical, closed. A1 fixes confirmed live (sources per fact, T4, short codes, file link, KB sources, added_in_version → ACT-006 completed with U-05). Problems: (1) A0: A4 sees the previous version's report and no changelog for this version yet → false blocking G2/M6 issues, REVISE every turn; (2) risk stays Critical at close: A3 never moves the batch-B hold to verified_effective and A2 keeps the F2 trigger; (3) A1/A3/A4 treat the team's typed updates as unverified relays (A4 M5 on ACT-006); (4) A4 item_ids are field paths ("risk.floors_applied"); (5) A2 legal text used banned phrase "all units tested"; (6) C-001 not updated in v2 (new claims C-005..7 instead; defensible)
- 12-07 · Fixes on branch `matteo/s1-close-fixes` (Giacomo, Junda, Alibek's platforms are down; done on their behalf with their OK; Serdar does A3 himself, message sent). Director decisions D-020 (team updates = company records; can confirm claims and back completed/verified_effective) and D-021 (F2 defect trigger ends once the containment is verified_effective) recorded in PROJECT.md §5, §6, §12. A0 (`pipeline.py`): A4 gets `a4_view` (no previous report/QA/outlook, provisional changelog entry for this version); risk recomputed after A3 so a same-turn verified_effective counts for F4. A1 prompt (Giacomo): D-020. A2 `a2_common.md` (Junda): D-021 F2 lift rule, D-020, banned phrases. A4 (Alibek): prompt (what A4 reviews, D-020, D-021, item_id = IDs only) + `_id_or_none` in `a4_critic.py`. +3 tests (both A0 tests fail without the fix); 466 passed, 2 skipped
- 12-07 · PR #29 (S1 close fixes) merged; local main updated. Reviewed Serdar's PR #28 (A3 D-020/D-021): verify from approved/in_progress/completed (status before this version; two history entries), hard checks for "done but in_progress" and "result over time but nothing verified", no false progress warning on A4 revise runs. Edge cases checked (revise run on an already-verified action, new actions have a first history entry). Merges cleanly with main; 483 passed, 2 skipped. Approved
- 12-07 · PR #28 merged; local main updated. UI: removed the custom cursor dot (`fx.js` + `site.css`): it lagged behind the mouse by design (22% easing per frame), ran a requestAnimationFrame loop forever and resized on hover, so the page looked glitchy. Branch `matteo/remove-cursor-dot`; UI tests 51 passed; local app restarted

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
