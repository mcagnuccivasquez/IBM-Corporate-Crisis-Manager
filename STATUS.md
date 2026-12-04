# STATUS — current state of the project

_Last updated: 2026-12-04 · by: Matteo (dec04-reviews session)_
_Last updated: 2026-11-25 16:10 · by: Alibek (a4-dedup-confirmed-candidates session)_

**Final:** Wed 2 Dec 2026 (roadmap date; current submission status to confirm with the team, see open question 4)

## Team
**Matteo** (project lead / director) · **Giacomo** · **Alibek** · **Serdar** · **Junda**

## Agents / components
| Component | Spec | Owner | Status | Next step |
|---|---|---|---|---|
| Foundations (`contracts.py`, `llm.py`, `kb.py`, KB extraction) | A0 | **Matteo** | done (PR #1) | `llm.py`: retry a call once when the connection drops mid-stream (A3 timed out live on 24 Nov); share the cached KB across agents to cut cost |
| A0 Orchestrator (`pipeline.py`, `app.py`, `diff.py`) + integration | A0 | **Matteo** | in progress | All agents run live (first full S1 v1 report on 24 Nov, CASE-005, $1.10 incl. one revise round). Next: multi-turn S1–S3 runs, close-out |
| A1 Evidence Analyst | A1 | **Giacomo** | done (PR #8) | Follow-up PR still open: attachment paths → `Source.file`; register cited KB sources (`kb_source`); product/market codes ("PCX-100", "DE") |
| A2a/b/c Impact assessors + `risk.py` | A2 | **Junda** | done (PR #6) + fix in review | `source_ids` check + prompt rule (no claim IDs) merged on `matteo/dec04-reviews`; D-017 economic Severity applied to `a2_economic.md`. Next: verify on a live S1 run (0 reference errors, economic S=2) |
| A3 Action Planner | A3 | **Serdar** | done (PR #10, #13) | Live since 24 Nov. Next: shorter plans (≈ $0.29/turn, 10k output tokens), status updates across turns |
| A4 Critic & Outlook | A4 | **Alibek** | done (PR #12) + fix in review | Dedup of confirmed pre-pass candidates merged on `matteo/dec04-reviews`; inline instructions aligned with the prompt (Matteo). Next: live check that a real T11 problem becomes blocking |
| A5 Report Writer (template + PDF) | A5 | **Serdar** | done (PR #2, #13) | Follow-up PR: page-1 "At a glance" box overflows with many P1 actions; D-016 (`find_personal_data` stops flagging @handles); skip quoted banned phrases; number check (dates/IDs); full names |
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
- [ ] P2 full loop (v2+, A3, A4, close)
- [ ] P3 scenarios S1–S3 pass, demo rehearsed
- [ ] Final submission (2 Dec)

## Open questions for the team
1. Do the instructors expect **IBM watsonx Orchestrate** / Bob to be used? (affects D-007)
2. LLM access: does each teammate have an Anthropic API key, or do we share one budget?
3. Who owns the final demo script?
4. Final submission (roadmap: 2 Dec): submitted from current `main`, or has the date moved?

## Recent sessions (newest first, keep 10)
- 2026-12-04 · Matteo · reviews: Junda's A2 `source_ids` fix + Alibek's A4 dedup merged on `matteo/dec04-reviews`; A4 inline instructions aligned; D-017 economic Severity = cost band; 367 tests → `sessions/2026-12-04_matteo_dec04-reviews.md`
- 2026-11-25 · Alibek · A4 dedup of confirmed pre-pass candidates: prompt fix, merge by (target, item_id), INT-4 test → `sessions/2026-11-25_Alibek_a4-dedup-confirmed-candidates.md`
- 2026-11-24 · Serdar · demo fixes: A3 live-API schema fix + guard test, v1 badge, "confirmed" check hard, checks.py merge damage repaired; 342 tests → `sessions/2026-11-24_serdar_demo-fixes.md`
- 2026-11-24 · Alibek · A4 pre-pass non-blocking: pre-pass hits→non-blocking, false-alarm prompt, docstring fix, basis_source_ids fix, dedup instruction, ACT-001 scenario rename → `sessions/2026-11-24_Alibek_a4-prepass-nonblocking.md`
- 2026-11-23 · Junda · A2 S1 live-run fixes: source_ids check= lambda + prompt fix (145 tests); economic S=3 vs S=2 flagged for Matteo → `sessions/2026-11-23_junda_a2-s1-fixes.md`
- 2026-11-23 · Alibek · A4 checks integration: `a4_critic.py`, prompt, 18 tests, Appendix C pass condition in all 7 expected.md files → `sessions/2026-11-23_Alibek_a4-checks-integration.md`
- 2026-11-23 · Matteo · reviews + D-015 + D-016: merged PR #8 (A1), #2 (A5), #10 (A3), #12, #13, #14; first fully live S1 run; Playback 2 overview → `sessions/2026-11-23_matteo_reviews-d015.md`
- 2026-11-23 · Serdar · A3 Action Planner: plan → code-built records, hard/soft checks, shared banned phrases (KB-04/S2), requirements audit of A3 + A5 → `sessions/2026-11-23_serdar_a3-actions.md`
- 2026-11-22 · Giacomo · A1 director-review fixes: prompt renamed `a1_evidence.md`, `_build_context_block`, `check=` KB-id lambda, 33 tests pass → `sessions/2026-11-22_giacomo_a1-evidence.md`
- 2026-11-22 · Matteo · integration: merged PR #6 (A2 + risk) and #7 (fixture + scenarios); `ACME_STUB_AGENTS` per-agent stub switch → `sessions/2026-11-22_matteo_integration.md`
