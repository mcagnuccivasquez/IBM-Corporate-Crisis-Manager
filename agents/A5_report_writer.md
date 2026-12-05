# A5 — Report Writer (narrative + PDF)

> **New chat? Load in this order:** `AGENTS.md` → `STATUS.md` → `PROJECT.md` (esp. §4, §7) → this file.
> **Owns:** `src/agents/a5_report.py`, `src/prompts/a5_report.md`, `src/prompts/a5_factcheck.md`, `src/report/` (`render.py`, `checks.py`, `template.html`, `static/report.css`, `static/fonts/`), `tests/test_a5_*.py`, `tests/a5_fixtures.py`, `tests/fixtures/a5_sample_state_v1.json`, `docs/a5_preview/`.
> **Updated 2026-12-05 (Serdar, session 6):** new PDF design (page-1 briefing, four visual rules, IBM Plex), hardened rendering (autoescape, JavaScript off, network blocked, bookmarks, metadata, audit HTML), case-data integrity warnings, five test cases. Earlier: sessions 1–5 (narrative checks, safety net, D-013, D-016, page-1 cap, multi-turn). Open points are under *Needs director review* in `sessions/2026-12-05_serdar_multiturn-s1.md`.

## 1. Role and inputs
A5 turns the validated **CaseState vN** into **Crisis Management Report vN**: the same structure every time, readable by an executive, **one PDF per version**.
A5 adds **no new facts or judgements**. Tables, counts and lists are copied from the case data by code. The only AI part is four short summary paragraphs, which code and an AI fact-check verify before they are printed.

| Input | From | Used for |
|---|---|---|
| `claims`, `sources`, `risk`, `impacts`, `stakeholders`, `outlook`, `open_questions` | A1, A2, risk engine, A3 | sections 1–5, 8, appendices |
| `actions` (with `status_history`, `options_considered`, `focus_related`) | A3 | section 6, page-1 P1 list, action pipeline |
| `changelog[-1]` (built by A0 before A5 runs) | A0 | "What changed", section 7 |
| `qa.issues` (A4 notes + A3 warnings as non-blocking issues, D-015) | A4, A3 via A0 | Appendix C (unresolved QA notes) |
| `closure` (closed cases) | A0 | page-1 closure box, section 9 |

## 2. Pipeline interface (D-013)
| Function | Signature | Notes |
|---|---|---|
| Narrative | `src/agents/a5_report.py` → `run(state, turn, prev_state) -> A5Output` | Returns `narrative` (dict, empty keys left out), `changes_summary` (→ `changelog[-1].summary`) and `narrative_warnings` (→ `report.narrative_warnings`): the narrative checks **plus** case-data problems prefixed `Case data:` (unknown citations, missing impact domains, version gaps). Never writes files, never crashes the run. |
| PDF | `src/report/render.py` → `render_pdf(state, pdf_path) -> Path` | Writes exactly `pdf_path` (A0 decides `cases/<case_id>/report_v<N>.pdf`) and the audit copy `report_v<N>.html` next to it. Never overwrites. Works inside or outside an asyncio loop (Streamlit). |
| Several PDFs | `render_pdfs([(state, path), ...]) -> [Path]` | One browser for all; checks every target before rendering anything. |

All Claude calls go through `src/llm.py` `call_structured` (D-011); A5 runs on the light model (Haiku 5.5, D-012) at effort `low`.

## 3. Split of work
| Part | Done by | Why |
|---|---|---|
| Counts, grouping, sorting, risk trend, risk-by-version rail, "what changed" list | **code**, pure function `build_view(state)` | exact, unit-tested without a browser |
| Tables (evidence, risk matrix, impacts, stakeholders, actions, sources, histories) | **code** (Jinja2 template) | no hallucination risk |
| Executive summary (≤80 words), Situation (≤150), What changed and why (≤120, v2+), Closure summary (≤120, closed only) | **AI** call `A5` | readability for an executive |
| Narrative checks (§7) and case-data integrity checks | **code** (`checks.py`, `render.integrity_warnings`) | reliable, free |
| Fact-check of the narrative | **AI** call `A5-factcheck` | catches real numbers or statuses used for the wrong thing |
| HTML → PDF | **code** (Playwright Chromium) | identical layout every version |

## 4. Fixed PDF structure and the requirement each part satisfies
**Page 1 is a briefing** (one page, capped lists). Then sections 1–8 (9 when closed), then appendices A–C. Every section is always present; an empty one prints **"None reported"** (or a specific line such as "Not assessed in this version").

| Part | What it shows | Requirement |
|---|---|---|
| Masthead | case ID, **Version N · replaces vN-1**, timestamp, status, focus, "Internal · decision-support draft" | PROJECT §7.0 header; versioning |
| Risk band | level word in the risk colour; trend: **First assessment / Unchanged since vX / Escalated from L (vN-1) / Lowered from L (vN-1)**; 4-step scale with a **↓ vN-1** marker on the previous level; risk-by-version rail (last 6 versions); evidence-confidence bar meter | §7.0 "Risk: previous → current", evidence confidence; visual rules 1–2 |
| Closure box *(closed only)* | remaining risk, number of open actions, reopen conditions | §7.9 |
| Executive summary | AI paragraph with clickable citations | readability |
| Evidence and actions summary | claims per group; **cumulative** action pipeline (Proposed ≥ Approved ≥ Completed ≥ Verified effective) + dropped count | at-a-glance status |
| Priority actions (P1) | up to 5 P1 actions with owner, timing, status, then "+ N more P1 actions → section 6" | decision-first page 1 (Matteo, session 5) |
| What changed since vN-1 | up to 5 changes **with their reasons**, then "N more changes in section 7"; v1: "First assessment" | every update shows the changes |
| Open questions | up to 4, then "+ N more → section 8" | §7.8 |
| How to read this report | ID legend (C-/U-/KB-/ACT-), category tags, P1–P3, risk ≠ evidence confidence | readability |
| **1. Situation** | AI paragraph | §7.1 |
| **2. Evidence** | three tables: Confirmed facts / Unconfirmed claims / Disproved or potentially misleading; claim, strength meter, sources with category tag and title, history ("New in v1 / Changed in v2 / No change since v2"); contradicted-by | §7.2 |
| **3. Risk and reasons** | overall level + trend + confidence; per domain S, L, score, why, floors; how the overall level was set | §7.3, PROJECT §6 |
| **4. Impacts** | reputational / economic / legal: impact, if left unaddressed, timeframe, affected, basis | §7.4 |
| **5. Stakeholders** | stakeholder, type, interest, impact on them, ACME contact | §7.5 |
| **6. Action plan** | P1 / P2 / P3 groups, sorted by `focus_related`; action, what it does, expected effect, result evidence, owner/approver, timing, status, basis; options considered (✓ Recommended / Alternative); **Outlook if the P1 actions succeed** (expected remaining risk, why, assumptions, cannot be estimated, pattern warnings) | §7.6, §7.7 |
| **7. Changes since vN-1** | risk previous → current + trend (also when unchanged); AI "what changed and why"; table: new evidence, claim changes, action changes, each with its reason (including revisions without a status change) | §7.8 |
| **8. Open questions** | question, owner, raised in version | §7.8 |
| **9. Case closure** *(closed only)* | closure summary, remaining risk, open actions with title and status, conditions for reopening | §7.9 |
| Appendix A · Sources cited | ID, title, file, date, category tag, historical flag, reliability note (only sources cited somewhere in the report) | §7 appendix A |
| Appendix B · Risk method | static text from PROJECT §6 (S × L scales, overall level, floors F1–F4) | §7 appendix B |
| Appendix C · Quality checks and history | narrative checks, case-data checks, safety net on other agents' texts, unresolved QA notes (A4, A3), claim history, action history | §7 appendix C |

Footer on every page: `CASE-001 · v3 · Internal · decision-support draft · Recommends only; executes no recalls, notifications or public statements.` and `Page X of Y`. PDF bookmarks follow the headings; metadata Title = `Crisis Management Report <case> v<N>`.

> Numbering note: PROJECT §7 numbers Outlook as 7 and "Changes + open questions" as 8. The new report keeps the **same order** but puts Outlook inside 6 and splits 7 (changes) and 8 (open questions), as the redesign brief asked. Listed for director review.

## 5. The four visual rules
1. **Risk level = colour + word + position on a 4-step scale.** The risk colours (green, amber, orange, red) are used for nothing else.
2. **Evidence strength and confidence = a monochrome bar meter** (1–3 bars), never a risk colour, so "strong evidence" is never read as "high risk".
3. **Every source citation shows its category** as a small tag: `current` (incident evidence), `record` (company record), `historical` (past case, not evidence), `informal` (working note), `assumption` (planning assumption), `reference` (policy/reference). Unknown IDs get a red "unknown" style.
4. **Action status = dot shape + word**: Proposed (empty ring), Approved (half), In progress (three quarters), Completed (full), Verified effective (ringed, green), Verified ineffective (red), Dropped (dashed, struck through). Readable in black-and-white print.

## 6. Rendering pipeline and safety measures
1. **Normalise**: the input (CaseState or dict) goes through `CaseState.model_validate`: missing optional data gets defaults, missing required data fails loudly.
2. **View model**: `build_view(state)` (pure) computes everything the page shows.
3. **HTML**: Jinja2 with **autoescape on** (user posts and emails can contain HTML or `<script>`) and **StrictUndefined** (a template asking for missing data fails, never prints a blank). Citations are linked by `linkify`, which escapes first.
4. **Audit copy**: the HTML is saved as `report_vN.html` next to the PDF (A0 already stores `state_vN.json` there).
5. **Print**: Chromium opens the file from a `file://` URL with `<base href>` = `src/report/static/`; **JavaScript disabled**; **every non-`file://` request aborted** (offline, same result every time). `page.pdf(A4, print_background, prefer_css_page_size, outline=True, tagged=True)`; older Playwright: same call without bookmarks, with a log line.
6. **Footer**: CSS `@page` margin boxes in IBM Plex (needs Chromium 131+, i.e. Playwright ≥ 1.49, now the minimum in `requirements.txt`). An older Chromium ignores margin boxes, so the renderer detects it and uses Chromium's own footer template instead (system font, same text, a log warning). The case ID is written into the CSS through `css_string`, which escapes quotes, `<`, `>`, `&`, so case data cannot break out of the style block.
7. **Metadata**: PyMuPDF sets Title, Author, Subject, Keywords (incremental save keeps the bookmarks).
8. **Never overwrite**: every target is checked before anything is rendered (`FileExistsError`).
9. **Citation check**: every cited ID must exist in the case data or the KB registry; unknown ones are printed with the "unknown" style **and** returned as `Case data:` warnings. Nothing is dropped silently.
10. **Layout safety**: long words/URLs wrap; table headers repeat; rows never split; a heading always has 40 mm of content after it (no orphan headings); only glyphs that Plex contains are used for symbols.

## 7. Checks on the narrative (agreed with Serdar, sessions 1–5)
| Check | Kind | On A5's narrative | On other agents' texts (safety net) |
|---|---|---|---|
| Invented numbers (digits and number words) | hard | retry once, then warning | — (A4's job) |
| IDs the case data never mentions | hard | retry once, then warning | — (shown with the "unknown" style) |
| Banned phrases (KB-10: authorities contacted, independent tests, all units tested; KB-03: remote/firmware fix for PCX-100; KB-09: password change proves no recording was viewed), incl. paraphrases; negated use is fine; allowed when the evidence affirms it | hard | retry once, then warning | warning |
| Personal data (D-016: a poster's @handle may appear in the internal report; a handle in a public DRAFT is flagged): emails (not @acme.example), phones, "R. Dubois" / "Ms Dubois" names (ACME staff from KB-02 allowed) | hard | retry once, then warning | warning |
| `changes_summary` missing from v2 on; `closure_summary` missing on a closed case | hard | retry once, then warning | — |
| "Confirmed/proven" about a claim that is not confirmed | hard | retry once, then warning | — |
| Risk level not in the risk data | soft | warning | — |
| Wording that may blame a customer (KB-10) | soft | warning | warning |
| Word limits | soft | warning (never cut) | — |
| AI fact-check: sentence vs case data | AI, soft | warning, never rewrites | — |

- All hard problems share **one** retry. A5 **never changes another agent's text**; the safety net only reports.
- If the narrative call fails: narrative = "Narrative not available (AI step failed)", a warning explains why, and the PDF is still produced. If the fact-check fails, the report says so.
- `narrative_warnings = None` means the checks did not run; `[]` means they ran and found nothing.

## 8. Rules
- No new facts, numbers or recommendations. An empty field prints "None reported".
- Neutral wording, no blame, no personal data. Drafts are marked by A3 as **DRAFT – requires approval by …**; A5 prints them as written and flags problems in Appendix C.
- File names: `cases/<case_id>/report_v<N>.pdf` + `report_v<N>.html` (A0 decides the folder). Never overwrite.

## 9. How to regenerate a report
```bash
python -m playwright install chromium                       # once per machine
python -m src.report.render cases/CASE-001/state_v3.json out/report_v3.pdf   # target must not exist
python -m pytest tests/test_a5_render.py tests/test_a5_multiturn.py tests/test_a5_narrative.py
```
Test cases (`tests/a5_fixtures.py`): **v1** first assessment · **v2** risk unchanged, action changes · **v3** risk escalated, new evidence, a disproved claim, an action verified effective · **v4** closing version · **edge** 40 claims, 25 actions, long words/URLs, `<script>` in user text, Turkish, empty lists. Before/after images: `docs/a5_preview/`.

## 10. Runtime prompts
- Narrative: `src/prompts/a5_report.md`; fact-check: `src/prompts/a5_factcheck.md`. `llm.py` adds `COMMON_RULES` and the KB block (D-011).

## 11. Design decisions
1. **HTML + Playwright Chromium, not ReportLab.** One template and stylesheet; the browser handles text flow, repeating table headers, bookmarks and tagged PDF. ReportLab would need hand-written layout code for every table and page break. Cost: a Chromium download, about 0.2 s per PDF.
2. **AI summaries kept, but fenced in (not a fully deterministic A5).** The brief suggested no LLM at all. We kept four short paragraphs because an executive needs the story in prose. The risk is contained: tables are code-only, the AI sees only the case data, code checks block invented numbers, unknown IDs, banned phrases, personal data and overclaiming (one retry), an AI fact-check runs after that, every warning is printed in Appendix C, and the PDF is still produced if the AI fails.
3. **Separate visual encodings for risk and evidence.** Risk = colour + word + scale position; evidence = grey bars. One colour scale for both was rejected: a reader could take "strong evidence" for "high risk". Status = shape + word, so the report also works in black-and-white print.
4. **Bundled IBM Plex fonts, rendering fully offline.** The same PDF on every laptop and server, with no network call. System fonts (different per OS) and web fonts (network, privacy) were rejected. For the same reason the footer is built with CSS margin boxes (Chromium's footer template ignores web fonts), symbols use only glyphs that Plex contains, and a test fails if any other font gets embedded.
5. **Pure view model + StrictUndefined.** All counting, grouping, sorting and the risk trend live in one pure function with unit tests; the template only displays. Logic inside the template was rejected: hard to test, and missing data would print as a silent blank.
6. **"What changed" built from the histories, not from the AI text.** Each claim/action history entry of this version is listed with its reason, plus new sources from A0's changelog; any A0 line not covered is added. Relying on the AI's summary alone was rejected: it could leave a change out.
7. **Immutable versions with an audit trail.** `report_vN.pdf` is never overwritten; the exact HTML that was printed is kept next to it, and A0 keeps `state_vN.json`. Overwriting one `report.pdf` was rejected: an earlier decision could no longer be checked.

## 12. Known limitations
- Emoji, Chinese, Arabic and other scripts fall back to a system font (checked: the layout holds; the glyphs look different per machine).
- Text copied from the PDF can contain extra spaces inside Turkish words (font subset changes); the printed page is correct.
- Rows never split across pages, so one extremely tall row (e.g. a 180-character unbroken word) can leave part of a page empty.
- The 40 mm rule after headings is a heuristic: a heading can still end a page with its one-line intro.
- The narrative check cannot judge meaning; that relies on the AI fact-check, which is itself an AI judgement. Small numbers inside IDs pass the number check; full names ("Rachel Dubois") are not detected.
- Needs Chromium (`python -m playwright install chromium`); PDF tests skip without it. With a Chromium older than 131 the footer falls back to a system font.
- The agent trace (`cases/<id>/trace.jsonl`) is not shown in Appendix C. The rail shows the last 6 versions.

## 13. Acceptance tests
- [x] v1–v4 + edge render; one PDF per version + HTML; an existing file is never overwritten.
- [x] All section headings in order in the PDF text and in the bookmarks; empty sections print their empty-state line.
- [x] Every claim, action and cited source ID from the input appears in the PDF text.
- [x] Trend: "First assessment", "Unchanged since v1", "Escalated from High (v2)", "Lowered from Critical (v3)".
- [x] Closing version: remaining risk, open actions, reopen conditions.
- [x] `<script>` in user text is escaped; the footer string cannot break out of its style block.
- [x] Unknown citation → "unknown" style in the PDF and a `Case data:` warning from `run()`.
- [x] Only IBM Plex fonts embedded; metadata title set; bookmarks present; footer "Page X of Y" on every page.
- [x] View model counts, cumulative pipeline, priority groups, rail and change items with reasons.
- [x] Renders inside a running asyncio loop; several PDFs with one browser.
- [x] Narrative checks (numbers, IDs, banned phrases, personal data, overclaiming, word limits) and the S1 v1 → v4 pipeline run (fake Claude).
- [ ] Live run on Haiku 5.5 with the team key (Matteo's S1 run, 7 Dec).
- [ ] PDF opened on Windows; clickable references checked by hand.
