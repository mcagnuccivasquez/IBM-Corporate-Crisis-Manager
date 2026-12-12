# STATUS — current state of the project

_Last updated: 2026-12-12 · by: Matteo (final-check session, 8–9 Dec)_

**Final presentation:** held **Wed 9 Dec 2026**. No further deadline set

## Team
**Matteo** (project lead / director) · **Giacomo** · **Alibek** · **Serdar** · **Junda**

## Agents / components
| Component | Spec | Owner | Status | Next step |
|---|---|---|---|---|
| Foundations (`contracts.py`, `llm.py`, `kb.py`, KB extraction) | A0 | **Matteo** | done (PR #1, #20, #37) | `llm.py` reconnects on a mid-stream drop and checks a stop signal on every streamed event. Nothing planned before the final |
| A0 Orchestrator (`pipeline.py`, `app.py`, `diff.py`, `src/ui/`, `src/scorecard.py`) + integration | A0 | **Matteo** | done | Live on Railway (D-018) and in IBM watsonx Orchestrate as an external agent (D-023, `src/api.py`, PR #39). S1 12/12, S2 6/6, S3 5/5 locally; S1/S2/S3 also pass on the public site (9 Dec). PR #40 A2 previous-version fix, #42 Test results on Railway + stuck tooltip. Next: check the Railway Test results page after the deploy |
| A1 Evidence Analyst | A1 | **Giacomo** | done (PR #8) | Follow-up PR still open: attachment paths → `Source.file`; register cited KB sources (`kb_source`); product/market codes ("PCX-100", "DE") |
| A2a/b/c Impact assessors + `risk.py` | A2 | **Junda** | done (PR #6) + fix in review | `source_ids` check + prompt rule (no claim IDs) merged on `matteo/dec04-reviews`; D-017 economic Severity applied to `a2_economic.md`. Next: verify on a live S1 run (0 reference errors, economic S=2) |
| A3 Action Planner | A3 | **Serdar** | in review (PR open, `serdar/d020-d021-a3`) | Multi-turn live since PR #21. D-020/D-021: team updates move actions to `completed` / `verified_effective` (also from in_progress, two history entries), hard checks with one retry, no false progress warning on revise runs. Next: Matteo's live S1 run 8 Dec (risk must drop at close) |
| A4 Critic & Outlook | A4 | **Alibek** | done (PR #12) + fix in review | Dedup of confirmed pre-pass candidates merged on `matteo/dec04-reviews`; inline instructions aligned with the prompt (Matteo). Next: live check that a real T11 problem becomes blocking |
| A5 Report Writer (template + PDF) | A5 | **Serdar** | done (PR #2, #13, #21) | New PDF design (page-1 briefing, IBM Plex, 4 visual rules), v2–v4 + close-out, D-016 done. Everyone: `pip install -U playwright && python -m playwright install chromium`. Later: quoted banned phrases, number check (dates/IDs), full names |
| Test scenarios S1–S3 + fixture states (QA lead) | A4 | **Alibek** | done (PR #7) | Keep expected results in line with D-016/D-017 |

_Assignment proposed by the director on 2026-11-21. Swap freely, but update this table._
Status values: not started · in progress · in review (PR open) · done · blocked

### Working notes
- Models (D-012): Sonnet 5.5 for A1–A4, Haiku 5.5 for A0/A5 (incl. `A5-factcheck`). Never Opus. Real costs per turn: `cases/<id>/trace.jsonl`.
- `ACME_STUB_AGENTS` in your own `.env` forces chosen agents to their stub; free runs: the app's "Stub agents" switch.
- PDF rendering needs `python -m playwright install chromium` on every machine that runs the app.

### Live coordination (not tracked in this file)
- **Who is working right now:** post one line in the group chat when you start and finish ("Starting A1 extraction, until ~20:00").
- **Who owns what:** one GitHub Issue per component, assigned to its owner. Comment on the issue before touching someone else's files.

## Milestone checklist
- [x] Plan reviewed, architecture decided (PROJECT.md D-001…D-008)
- [x] GitHub repo created, all teammates invited
- [x] Owners assigned in the table above (proposal; confirm with the team)
- [x] P0 foundations merged
- [x] P1 thin slice: S1 → v1 PDF (all agents live, 24 Nov)
- [x] Playback 2 (24 Nov)
- [x] P2 full loop (v2+, A3, A4, close)
- [x] P3 scenarios S1–S3 pass (8 Dec: 12/12, 6/6, 5/5; again on the public site 9 Dec)
- [x] Final presentation (9 Dec)

## Open questions for the team
1. ~~Do the instructors expect **IBM watsonx Orchestrate** / Bob to be used?~~ Yes: connected as an external agent (D-023)
2. LLM access: does each teammate have an Anthropic API key, or do we share one budget?
3. Who owns the final demo script?

## Recent sessions (newest first, keep 10)
- 2026-12-09 · Matteo · final check + after the presentation: S2/S3 rechecked locally and via watsonx Orchestrate (external agent, D-023, PR #39), A2 previous-version fix (#40), Team LinkedIn (#41), slide 11 risk matrix; S1 + S2 pass on the public site; Test results on Railway + stuck tooltip fixed (#42); 523 tests → `sessions/2026-12-08_matteo_final-check.md`
- 2026-12-08 · Matteo · 5–8 Dec: llm stream reconnect, Railway deploy, live S1–S3 runs and fixes (D-018–D-022, D-021 in code, A1 revise crash, F3 likely), app features (timeline, Test results, Stop, loader, font), team guides; S1 12/12 · S2 6/6 · S3 5/5; 511 tests → `sessions/2026-12-05_matteo_llm-stream-retry.md`
- 2026-12-07 · Serdar · A3 D-020/D-021 after the live S1 run: team updates → completed / verified_effective (verify also from in_progress, two history entries), 2 hard checks, revise-run false warning fixed; 480 tests → `sessions/2026-12-07_serdar_d020-d021-a3.md`
- 2026-12-05 · Serdar · multi-turn S1 + A3 production pass + A5 PDF redesign: Matteo's 6 points, A3 state machine/graceful failure/spec, A5 new design (Plex, page-1 briefing, hardened rendering, 5 test cases), D-016; 448 tests → `sessions/2026-12-05_serdar_multiturn-s1.md`
- 2026-12-05 · Matteo · reviews + redesign: A2 `source_ids` fix and A4 dedup merged (PR #17), D-017 economic Severity, final moved to 9 Dec, app redesign (white + sakura theme, intro, orb, How to use / Workflow / Team pages, PR #18); S1 v1→v4 fixes requested from Serdar + Giacomo → `sessions/2026-12-04_matteo_dec04-reviews.md`
- 2026-11-25 · Alibek · A4 dedup of confirmed pre-pass candidates: prompt fix, merge by (target, item_id), INT-4 test → `sessions/2026-11-25_Alibek_a4-dedup-confirmed-candidates.md`
- 2026-11-24 · Serdar · demo fixes: A3 live-API schema fix + guard test, v1 badge, "confirmed" check hard, checks.py merge damage repaired; 342 tests → `sessions/2026-11-24_serdar_demo-fixes.md`
- 2026-11-24 · Alibek · A4 pre-pass non-blocking: pre-pass hits→non-blocking, false-alarm prompt, docstring fix, basis_source_ids fix, dedup instruction, ACT-001 scenario rename → `sessions/2026-11-24_Alibek_a4-prepass-nonblocking.md`
- 2026-11-23 · Junda · A2 S1 live-run fixes: source_ids check= lambda + prompt fix (145 tests); economic S=3 vs S=2 flagged for Matteo → `sessions/2026-11-23_junda_a2-s1-fixes.md`
- 2026-11-23 · Alibek · A4 checks integration: `a4_critic.py`, prompt, 18 tests, Appendix C pass condition in all 7 expected.md files → `sessions/2026-11-23_Alibek_a4-checks-integration.md`
