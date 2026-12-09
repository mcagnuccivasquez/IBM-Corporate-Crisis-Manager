# Session · 2026-12-08 · Matteo · final-check

| Field | Value |
|---|---|
| Who | Matteo (A0 owner, director) |
| Start → end | 19:34 → … |
| Tool / LLM | Claude Code (Opus 5.5) |
| Working on | Final check before the presentation: live S2 and S3 on localhost (all agents real) |
| Branch | matteo/final-check |
| Goal | Confirm S2 and S3 still pass after today's changes (D-022, Stop button / background runs, loader, font) |

## Log
- 19:34 · Session start: main up to date (PR #38). Local app restarted twice: the external D: drive disconnected again (Streamlit's static folder briefly "missing", then a segfault). No space on C: for a second copy (Matteo); advised USB selective suspend off, direct USB port, backup PDFs of the demo cases
- 19:34 · Plan: S2 (2 turns) and S3 (1 turn) run manually by Matteo on localhost, each in a new case; checked by Claude against the expected files and the Test results scorecard
- 19:45 · S3 attempt = CASE-018, but run with the "Stub agents" switch on (no AI calls; fixture report High/F1) + one stopped attempt in its chat → to be rerun with stubs off. CASE-017 (01:23 last night): A1 call only, no version, no chat (invisible in the case list); likely a Stop test on the pre-#37 app process. Cleanup of CASE-017/018 proposed, waiting for Matteo's OK
- 19:50 · Matteo set up the IBM watsonx Orchestrate ADK (`orchestrate env add -n crisis … --activate`); ADK 2.20.0 is installed in the project .venv. Checked: anthropic 2.12.0, pydantic 2.14.4, streamlit 1.67.0, playwright 1.65.2 still within requirements.txt; core tests (llm, pipeline, contracts, app) 79 passed
- 20:30 · Orchestrate requirement (Matteo): connect the pipeline as an external agent (option 1). Protocol checked in IBM's watsonx-orchestrate-developer-toolkit `external_agent/spec.yaml` + README: POST /chat/completions, X-IBM-THREAD-ID, Bearer/X-API-Key, SSE `thread.run.step.delta` (thinking / tool_calls / tool_response) + `thread.message.delta`, `data: [DONE]`. Built `src/api.py` (Starlette, no new deps: each agent step = tool call + response; heartbeat every 20 s; thread → case map; case from history fallback; signed PDF links; refuses without ORCHESTRATE_API_KEY; client disconnect → cancel), Dockerfile `ACME_SERVICE=api` switch (web app unchanged), requirements starlette/uvicorn, `orchestrate/` (external agent YAML, optional native front desk, README with Railway + ADK steps), D-023 in PROJECT.md. Bug found in the live local curl: steps lost when a run finishes between two polls → fixed + regression test (fails without the fix). +10 tests; full suite 521 passed, 2 skipped. Branch `matteo/orchestrate-external-agent`
- 21:00 · PR #39 merged. Railway: second service `desirable-rebirth` (ACME_SERVICE=api, own volume, public domain …-863c1edd.up.railway.app); /health ok, unauthorised calls refused, live call with the secret: HTTP 200, full stream in 2 s. Orchestrate (env `crisis`): `acme_crisis_manager` imported from a git-ignored `orchestrate/*.local.yaml` (secret), `acme_crisis_desk` (native, collaborator, default model groq/openai/gpt-oss-120b; the Llama model in the YAML isn't offered). An external agent can't be run on its own ("Agent not found"); via the desk it works: S3 in the Orchestrate chat → CASE-001 (Railway api volume) Medium, C-003/C-004 misleading, clarification, no hold, PDF link works
- 21:10 · Review of that report (CASE-001_report_v1.pdf, 23 pages) against the KB: no invented facts (KB-07 handle/date/capture, KB-08 30 W adapter/test/nine questions, KB-03 Jan 2026, KB-05 420/18/2, KB-12/13 €150k/€330k as upper bounds). One real error: A2's reasons on a v1 say "raised from 2 to 3 / unchanged since the previous assessment". Cause (A0): on an A4 revise run A2 read this version's own first draft in state.impacts as the previous assessment. Fix: `run_a2` gives A2 the previous version's impacts (none on v1). Regression test fails without the fix ([(1, None), (1, 2), …]). 522 passed, 2 skipped. Also: 2 Appendix C false alarms ("makes no claim about authorities contacted or independent tests" read as use) left as is. Tracked `acme_crisis_manager.yaml` had the secret pasted locally (never committed) → restored to the placeholder. Branch `matteo/a2-prev-version`
- 21:40 · PR #40 merged. Deleted CASE-017 (A1-only leftover from 01:23) and CASE-018 (stub run) with Matteo's OK, so the Test results page only shows real runs. Team page: LinkedIn links for all five (Serdar's URL without tracking parameters, Alibek's on https), opening in a new tab; checked in the browser (5 links, no "coming soon"); UI tests 13 passed. Branch `matteo/team-linkedin`
- 22:00 · PR #41 merged. Final check through watsonx Orchestrate (acme_crisis_desk → acme_crisis_manager → Railway api): S2 turn 1 = CASE-002 v1 High + F3 (23 pages; KB facts checked: KB-04 18,000/12,000, KB-05 310/7/2, KB-09 SC-219, KB-01 40% / Milan; SC-219 precedent only; no 'data is safe'; no 'previous assessment' on v1 → A2 fix live). S2 turn 2 = CASE-002 v2 High + F3 kept for the one unexplained session, status open, 'Closure is not recommended yet', ACT-001/ACT-008 completed, new ACT-009 (explain session + platform) and ACT-010 (contain after preserving logs, answers A4's v1 note), C-007 confirmed-but-unknown-if-viewed, nothing disproved; 31 pages. Minor: C-003/C-004 history not updated in v2 (A4 note), one partly answered open question still listed, Appendix C use-vs-mention false alarms ('for example, that the reset proves…'). S3 via Orchestrate = CASE-001 (21:00 entry). Both pass
- 22:25 · Presentation (Canva export by Giacomo, `assets/group name undecided.pdf`, 23 slides): blank slide 11 filled with a risk matrix in the deck's slide-10 style (title 'Risk Matrix: Severity × Likelihood', 4×4 S×L grid in the app's level colours, axis labels, Low/Medium/High/Critical legend, 3 steps 'how a level is set' and the S1 example S3×L2=6 → Medium → F1 → High). Saved as a copy `assets/group name undecided (with risk matrix).pdf` (vector overlay, original untouched) and `assets/slide11_risk_matrix.png` (3840×2160) for the Canva file. Not committed
- 12-09 11:00 · After the presentation: scenario runs on the public site (Railway website) for the Test results history. S1 = CASE-002 v1 High+F1 → v2 Critical+F2 → v3 Critical (hold completed, F2 kept) → v4 closed High (ACT-005 verified_effective, F2 lifted under D-021 in all 3 lenses, F4 names ACT-005, F1 keeps High; expected file accepts Medium or High; local CASE-015 also closed High). S2 = CASE-003 v1 High+F3, v2 High, F3 kept for the unexplained session, open, ACT-007 investigates it. All PDFs checked against the KB: no invented facts. Minor: Appendix C use-vs-mention false alarms ('examples are implying that a password change… proves…'), A4 caught an economic reason with PowerCharge wording in S2 v2 (non-blocking)
- 12-09 11:30 · Two public-site bugs reported by Matteo. (1) Test results page said "No saved scenario runs yet" on Railway: `.dockerignore` drops `tests/` except fixtures, so `tests/scenarios/` (which `src/scorecard.py` matches runs against) wasn't in the image → added `!tests/scenarios/` + guard test (`test_docker_image_keeps_the_scenarios`). (2) Chart tooltip text ("level Critical", "Floors / Team message / Action moves") stuck at the top of every page: the Vega tooltip element stays on document.body, and Streamlit's tooltip CSS goes away with the chart, so it showed as plain text → `site.css` keeps `#vg-tooltip-element` fixed + hidden unless `.visible`, and `loader.html` hides it when the pointer leaves a chart and on page change. Checked in the browser with the old and new code (old: text shown after closing the dialog and after the tab change; new: shown on hover, hidden after). Full suite 523 passed, 2 skipped. Branch `matteo/public-site-fixes`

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
