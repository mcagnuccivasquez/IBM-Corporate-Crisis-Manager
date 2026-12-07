# A3 — Action Planner

> **New chat? Load in this order:** `AGENTS.md` → `STATUS.md` → `PROJECT.md` (esp. §4 actions, §8 KB) → this file.
> **Owns:** `src/agents/a3_actions.py`, `src/prompts/a3_actions.md`, `tests/test_a3_*.py`.
> **Owner:** Serdar. History: session 3 (built, PR #10), session 4 (live-API schema fix, PR #13), session 5 (multi-turn S1, Matteo's points), session 6 (production-quality brief: state machine, coverage, S3 trap, graceful failure, this document), session 7 (D-020 / D-021 after Matteo's live S1 run on 7 Dec: the team's updates move actions to the status they support; containment verified at close).
> Replaces the original 3a/3b/3c split (D-003): one planner sees all three domains and produces **one coherent plan**.

## 1. Role
A3 turns the current picture of the crisis (A1's evidence, A2's impacts and the risk level, the stakeholders, the plan so far and the user's latest update) into a **prioritised, grounded action plan with owners and timing**, and keeps that plan **consistent from one report version to the next**. It also keeps the **stakeholder map**.
A3 **drafts and recommends**. It never executes recalls, notifications or public posts, and never claims something was done unless the user said so.

Requirements it covers (PROJECT §2): R8 stakeholders, R9 priority actions with owners and timing + ≥ 2 options for major decisions, R10 what each action does, R11 status tracking up to "proven to work", R18 drafts only. R13 (changes per version) together with A0's diff.

## 2. Inputs and outputs
| | |
|---|---|
| **Called by** | A0 (`src/pipeline.py`), every NEW_INFO / ACTION_UPDATE / CLOSE turn, after A1 → A2 → risk; once more if A4 says REVISE for A3 |
| **Reads** | claims (A1), sources incl. `sources_registered_this_turn`, the 3 impacts + risk (A2, `risk.py`), focus, the action register and stakeholders so far, open questions, this turn's user message, A4's unresolved issues for A3. The KB (13 files) comes with every call (`llm.py`, cached) |
| **Returns** | `A3Output(actions, stakeholders, warnings)` (`src/contracts.py`): only **new or changed** actions as full `Action` records; the full stakeholder map when it changed (`[]` keeps the old one); warnings (D-015) |
| **Consumed by** | A0 merges actions by ID and never deletes; it turns each warning into a non-blocking `QAIssue(target="A3")`. A4 criticises the plan. A5 prints section 6 (action plan), page 1 (P1 actions), section 8 (action changes via A0's `diff.py`), section 9 (open actions on close) and Appendix C (A3 notes). On CLOSE, `closure.open_actions` is computed by the pipeline and `reopen_conditions` come from A4 |

## 3. Rules (in the prompt **and** enforced in code where possible)
1. **Grounded.** Every action cites ACME files or incident sources (`basis_source_ids`), or says "no precedent / general knowledge". Unknown IDs are rejected.
2. **Evidence status.** An action resting only on an unconfirmed claim is an investigation or a proportionate precaution. Never act on a disproved or misleading claim; if every claim is disproved/misleading (e.g. an old post re-shared), no hold, recall or escalation: a factual clarification instead (scenario S3).
3. **Source category.** Historical cases (KB-06…KB-09) justify an approach, never a current fact; SC-219 is not generalised; the #4471 cable explanation never closes a smoke report. An informal note (KB-10) cannot be the only basis of a P1 action.
4. **Policy and people.** Owners and approvers only from the contact sheet (KB-02). CEO approves recalls/withdrawals/large remedies (KB-12); Sophie Laurent for injury, authority or personal data; Elena Rossi for public/media messages; Maya Chen for technical wording. No remote fix for PCX-100 (KB-03); never ask for passwords or recordings (KB-04).
5. **No execution.** External steps are preparation for a human decision; public texts are drafts marked **"DRAFT – requires approval by …"** (no social handles in them, D-016; no "all units tested" / "authorities contacted" / "independent tests" unless true, KB-10).
6. **Lifecycle honesty.** A status moves only on a fact the user reported this turn, citing this turn's evidence. The crisis team's updates about ACME's own actions are company records and enough evidence (D-020). Done / in place / sent / live = `completed` (a hold in place is completed although it keeps running); `in_progress` only while it is being set up. `verified_*` only for an action under way before this version (approved, in progress or completed) when the team reports its result over time (D-021). `completed` ≠ `verified_effective`.
7. **Continuity.** Same ID for the same action across versions; progress reported in plain words updates the existing action (matched by meaning), it is never re-created. Nothing is deleted: an action is `dropped` with a reason. Revisions without a status change keep their reason in the history.
8. **Coverage.** Every Medium+ impact has at least one action; every High/Critical impact has at least one **P1** action (or an explicit "no action, because …").
9. **Short and plain.** v1: the 5–7 actions that matter now; short texts, ≤ 3 options, each ending with its probable result; `expected_effect` is an observable result.

## 4. Priority and timing
| Priority | Meaning | Typical actions | Timing |
|---|---|---|---|
| **P1** | Now | Containment/safety for a High/Critical impact, evidence capture, anything with an external deadline, investigations whose result could change the risk level | within 24h (sooner at Critical) |
| **P2** | This week | Remediation, stakeholder outreach, follow-up investigations, monitoring a trend | 1–7 days |
| **P3** | Later | Prevention and improvement (e.g. the incident playbook, KB-02/05/10) | > 7 days or ongoing |

The AI assigns the priority from this table (it is in the prompt); code warns when a P1 action's timing is not "now / within 24h" and when a High/Critical impact has no P1 action. *Why not a fully computed priority:* see Design decision 6.

## 5. Status state machine (code: `ALLOWED_TRANSITIONS`, `transition_allowed`)
```mermaid
stateDiagram-v2
    [*] --> proposed
    [*] --> approved: user reports it
    [*] --> in_progress: user reports it
    [*] --> completed: user reports it
    proposed --> approved
    proposed --> in_progress
    proposed --> completed
    proposed --> dropped
    approved --> in_progress
    approved --> completed
    approved --> dropped
    in_progress --> completed
    in_progress --> dropped
    completed --> verified_effective: result over time (D-021)
    completed --> verified_ineffective: result over time
    approved --> verified_effective: in place AND working, one message (2 history entries)
    in_progress --> verified_effective: in place AND working, one message (2 history entries)
    verified_effective --> [*]
    verified_ineffective --> [*]: propose a follow-up action
    dropped --> [*]
```
Every move needs a user-reported fact in this turn and cites this turn's evidence (`result_evidence_source_ids`; `dropped`/`proposed` excepted). Any other move is rejected (hard check → retry); if the AI insists, the move is **not applied** and the previous version of the action stays, with a note in Appendix C.

**Verified (`verify_allowed`, session 7, D-021).** Judged on the status **before this version** (`status_before`): `completed`, `approved` or `in_progress` in an earlier version. When the team says in one message that an approved / in-progress action is in place **and** working ("the hold is holding, no new smoke or fire reports in 5 days"), code records two entries in this version: `→ completed` ("Completed (reported together with its result): …") and `→ verified_effective`. Never for a new or merely proposed action. Because it looks at the status before this version, an A4 revise run cannot verify an action that its first run completed in the same version. Why: in the live S1 run the hold stayed `in_progress` at v3, so the old rule ("verified only after completed in an earlier version") blocked it at v4 and the risk could not come down at close (F4).

## 6. Code vs. AI
| The AI (Sonnet 5.5, effort high, one structured call via `llm.call_structured`) | Code (deterministic, unit-tested) |
|---|---|
| Which actions are needed, their wording, rationale, options with probable results, draft statements, stakeholder map | Action IDs (continue, never reused) and the records themselves |
| Matching the user's plain-words progress to an existing action | Status state machine, verify rule (`verify_allowed`), this turn's evidence |
| Choosing P1/P2/P3 from the table | Coverage (Medium → action, High/Critical → P1 action), P1 timing |
| Reasons for every change | History entries (status changes **and** revisions), duplicate detection |
| | Source validation (registry + KB), KB-02 people, banned phrases, personal data, handles in drafts, S3 trap |
| | A0's `diff.py` computes the per-version action changes shown in the report |

## 7. Validation pipeline (per version)
1. **Input:** compact JSON of the case (claims, sources, impacts, risk, register, stakeholders, open questions, this turn, `sources_registered_this_turn`, A4 issues for A3). The KB is in the cached system prompt.
2. **One call** with a strict schema (`A3Plan`: every field required, nothing nullable, see §9).
3. **Hard checks** run inside `call_structured(check=…)`; any problem → **one retry** with the list of problems.
4. **Build the records** in code (`assemble`).
5. **Finalize:** illegal status moves are not applied, unknown source IDs are removed; each fix becomes a warning.
6. **Soft checks** → warnings (coverage, options, approvers, informal-only P1, DRAFT label, P1 timing, plan size, progress without a status change). No change at all → the AI's `no_change_reason` is shown.
7. **Never crash the run:** if the call fails (timeout, API error, invalid twice), A3 returns no changes and a warning; the previous plan stays and the version is still produced (session 6, after the 24 Nov timeout).

## 8. Checks
| Check | Kind |
|---|---|
| Owner, approver or stakeholder contact not on the KB-02 contact sheet | hard |
| Unknown `basis_source_ids`; `result_evidence_source_ids` not registered evidence about this incident (KB files can't prove a result) | hard |
| Change to an unknown action, or the same action changed twice; empty reason | hard |
| Invalid action (e.g. `verified_*` without result evidence) | hard |
| New action that repeats (or nearly repeats) a live action's title: update it in `changes` | hard |
| Status move not allowed by the state machine; `verified_*` for an action not under way before this version | hard |
| Moved to `in_progress` although its reason quotes the team saying it is done / in place / held / sent / contacted / live (D-020; negations such as "not in place yet" excepted) | hard |
| The team reports a result over time ("is holding", "no new … in the past N days", "back to baseline") but no containment action that could be verified became `verified_*` (D-021; the message names the candidates) | hard |
| Status change without this turn's evidence; status change when the user reported nothing | hard |
| Containment (hold/recall/withdrawal) when every claim is disproved or misleading (S3) | hard |
| Banned phrases (KB-03/04/09/10, S2) and personal data in A3's texts; social handle in a DRAFT (D-016) | hard |
| Empty title or `what_it_does`; `focus_related` missing when the case has a focus | hard |
| High/Critical impact without an action / without a P1 action; Medium impact without an action | soft |
| Major decision without ≥ 2 options and exactly one chosen | soft |
| Recall/withdrawal without the CEO; injury/authority/personal-data action without Legal/DPO; public statement without Elena Rossi | soft |
| P1 action based only on an informal note; communication action without a DRAFT text; P1 timing not within 24h | soft |
| No basis and no "no precedent" label; empty `expected_effect`; > 7 new actions; progress reported but no status changed (counts moves already made by an earlier A3 run of this version, so A4 revise runs no longer trigger it); no stakeholder map in v1 | soft |

Content checks only look at new or substantively changed actions (a change of the focus flag alone does not re-criticise old content).

## 9. The plan format (LLM output, `A3Plan`)
```json
{
  "new_actions": [ { "title": "...", "what_it_does": "...", "owner": "...", "approver": "", "timing": "within 24h", "priority": "P1",
                     "focus_related": true, "domains": ["economic"], "options_considered": [ ... ], "basis_source_ids": ["KB-12"],
                     "expected_effect": "...", "initial_status": "proposed", "result_evidence_source_ids": [], "reason": "..." } ],
  "changes":     [ { "action_id": "ACT-001", "new_status": "completed", "reason": "User: hold done", "result_evidence_source_ids": ["U-03"],
                     "title": "", "what_it_does": "", "owner": "", "approver": "", "timing": "", "priority": "unchanged",
                     "focus_related": "unchanged", "domains": [], "options_considered": [], "basis_source_ids": [], "expected_effect": "" } ],
  "stakeholders": [ { "name": "...", "type": "external", "interest": "...", "impact": "...", "acme_contact": "" } ],
  "no_action_reasons": [ "economic: no action, because …" ],
  "no_change_reason": ""
}
```
Every field is **required** and **nothing is nullable**: the live API compiles the schema into a grammar and rejected the first version (31 optional + 15 nullable fields). "None / unchanged" = `""`, `[]` or `"unchanged"`. An offline test fails if an optional or nullable field is added again.

## 10. Design decisions (for the review)
1. **The AI writes a plan; code writes the records.** *Rejected:* letting the AI return full `Action` objects. It could reuse IDs, break the history or forget the version; code makes those errors impossible instead of merely unlikely.
2. **Required-only schema with sentinel values.** *Rejected:* optional/nullable fields (natural in Python). The live API refused the grammar as too large; `""`/`[]`/`"unchanged"` keep it small, and a guard test keeps it that way.
3. **Hard vs soft checks with one shared retry.** *Rejected:* retrying on every finding, or never retrying. Reliable rules (people, sources, state machine, banned phrases) deserve a retry; heuristics (coverage, timing words) would cause useless retries, so they only warn, visibly, in Appendix C.
4. **Status needs a user-reported fact and this turn's evidence; "verified" only for an action under way before this version and a result over time.** *Rejected:* letting the AI infer progress, or allowing verified for a new or proposed action. That would let the risk drop under F4 without proof and confuse "done" with "worked". *Changed in session 7 (live run):* the stricter rule "verified only after completed in an earlier version" blocked the close when the hold had been recorded as `in_progress`; an in-progress action reported in place and working is now verified, with both steps in the history.
8. **The team's updates are records, not hearsay (D-020).** *Rejected:* treating "Luca confirmed 3,000 units are held" as an unverified relay. The team using the tool is ACME; its reports about its own work are first-hand. Leaving actions `in_progress` "to be safe" kept the risk Critical at close in the live run.
5. **Never delete, never crash.** *Rejected:* removing obsolete actions, or failing the version when A3 fails. Actions are dropped with a reason; on an AI failure the previous plan stays and the report says so. A crisis report with yesterday's plan is better than no report.
6. **Priority by the AI from a written table, not a computed formula.** *Rejected:* a deterministic priority function. The brief's table contradicted our own scenarios (S1 expects "monitor the ticket trend" and "test batch A" as P2), and needed new contract fields (action type). The table is in the prompt; code checks the parts that are certain (P1 timing, P1 coverage of High impacts).
7. **One planner, not three (D-003).** *Rejected:* 3a/3b/3c per domain. Actions are cross-functional (a hold is economic, legal and reputational), three planners would conflict or duplicate; the prompt still works through the three lenses before consolidating.

## 11. Known limitations
- Matching plain-words progress to an action is the AI's job; code catches near-duplicate titles but not a duplicate with a completely different wording.
- Priorities follow the table but are the AI's judgement (Design decision 6).
- Revisions are kept in the history but A0's `diff.py` lists only status changes in "Action changes" (proposal to the director).
- Probable results of options are free text inside `cons` (no contract field).
- The D-020/D-021 checks read English wording (done, in place, held, contacted, live, is holding, no new … in the past N days, back to baseline); other phrasings rely on the prompt alone. They retry once; if the model still disagrees, its plan is kept and the note shows in Appendix C.
- Content quality (the *right* actions) is only visible in live runs; the optional live tests (`tests/test_a3_live.py`, `ACME_LIVE_TESTS=1`) check the basics.

## 12. Acceptance tests
- [x] IDs stable across versions, never reused; duplicates (exact and near) rejected; S1 path v2 → v3 → v4 with history (tests).
- [x] Every allowed and forbidden status transition (parametrised test); illegal move reverted after the retry.
- [x] Status change needs this turn's evidence; `verified_*` only for an action under way before this version; nothing changes without a user report.
- [x] D-020: done / held / contacted / live reported as `in_progress` → retry → `completed`; negations allowed; a team update (company record) is valid evidence.
- [x] D-021: in-progress hold reported "holding, no new reports in 5 days" → `verified_effective` with two history entries; result over time with no verification → retry, then a warning with the plan kept; A4 revise run cannot verify an action completed in the same version and no longer triggers the progress warning; S1 v1 → v4 through the pipeline with the live-run path (report shows both steps).
- [x] Unknown sources rejected, then removed with a warning; KB files can't be result evidence.
- [x] No containment when every claim is disproved/misleading (S3); containment allowed with an unconfirmed claim.
- [x] Coverage (Medium → action, High → P1), informal-only P1, DRAFT label, Elena for public statements, P1 timing, plan size, no-change reason.
- [x] Banned phrases, personal data, handles in drafts (D-016).
- [x] A3 failure keeps the previous plan; the pipeline version is still produced (pipeline test).
- [x] Schema guard (required-only, no nullable); the stub pipeline runs; offline S1 v1 → v4 through the pipeline.
- [x] Live: S1 turns 1–4 on Sonnet 5.5 (Matteo, 7 Dec, CASE-007): no duplicates, ACT-006 completed with that turn's source; problems found → session 7.
- [ ] Live: S1 again after session 7 (Matteo, 8 Dec afternoon): hold and retailer reply `completed` at v3, hold `verified_effective` at v4, no "progress but no status changed" warning.
