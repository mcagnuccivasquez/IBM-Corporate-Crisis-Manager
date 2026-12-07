"""A1 — Evidence Analyst
======================
Owned by: Giacomo Castelmare
Spec:     agents/A1_evidence_analyst.md
Prompt:   src/prompts/a1_evidence.md

Entry point
-----------
    from src.agents.a1_evidence import run
    output: A1Output = run(state, turn)

The function sends one structured LLM call (Claude Sonnet 5.5) and returns an
A1Output instance. A0 merges the result into CaseState by source_id / claim_id.

Contract rules A1 must honour (enforced again by contracts.py validators):
- Sources:  new U-xx IDs, continuing from the highest existing one.
- Claims:   every claim needs ≥1 source_id and ≥1 change_history entry;
            status must equal the last change_history entry's `to` field.
- Updates:  return the full claim (with the new change_history entry appended);
            A0 merges by claim_id and checks that history is preserved.
- open_questions: raised_in_version = state.version (the *new* version A0 is building).
- Sources:  added_in_version is set in code after the call (new = state.version,
            existing = unchanged); A3 relies on it to accept this turn's evidence.

Fixed in code after the call (not trusted to the model), see `_post_process`:
- added_in_version (above);
- Source.file of new uploads = the exact attachment path, so A0 can map it to its U-xx;
- KB files cited by claims are registered as sources (registry entry, origin 'kb');
- product / market short codes ("PCX-100", "DE"/"IT"/"FR") so claims match across turns.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.contracts import A1Output, CaseState, TurnInput
from src.kb import SOURCE_REGISTRY, kb_source, unknown_kb_ids
from src.llm import call_structured, file_block, load_prompt


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _next_source_id(state: CaseState) -> str:
    """Return the first free U-xx ID (zero-padded to 2 digits minimum)."""
    nums = [
        int(s.source_id[2:])
        for s in state.sources
        if re.match(r"^U-\d+$", s.source_id)
    ]
    return f"U-{(max(nums) + 1) if nums else 1:02d}"


def _next_claim_id(state: CaseState) -> str:
    """Return the first free C-xxx ID (zero-padded to 3 digits minimum)."""
    nums = [
        int(c.claim_id[2:])
        for c in state.claims
        if re.match(r"^C-\d+$", c.claim_id)
    ]
    return f"C-{(max(nums) + 1) if nums else 1:03d}"


def _build_context_block(state: CaseState, attachments: list[str] | tuple = ()) -> str:
    """Serialise existing case state + ID allocation hints as a text string."""
    next_src = _next_source_id(state)
    next_clm = _next_claim_id(state)
    files = "".join(f"  {i}. {p}\n" for i, p in enumerate(attachments, 1))
    files_block = (
        f"\n=== Attachments in this turn (same order as the content blocks) ===\n{files}"
        f"Register each as a user_upload source with `file` set to its exact path above.\n"
        if attachments else ""
    )

    existing = {
        "case_id": state.case_id,
        "version": state.version,
        "existing_sources": [s.model_dump(mode="json") for s in state.sources],
        "existing_claims": [c.model_dump(mode="json") for c in state.claims],
        "open_questions": [q.model_dump(mode="json") for q in state.open_questions],
    }

    return (
        f"=== ID allocation (do not reuse existing IDs) ===\n"
        f"Next source ID : {next_src}  (then {next_src[:-2]}{int(next_src[2:])+1:02d}, …)\n"
        f"Next claim ID  : {next_clm}  (then {next_clm[:-3]}{int(next_clm[2:])+1:03d}, …)\n"
        f"Current case version: {state.version}\n"
        f"Use `raised_in_version: {state.version}` for all new open_questions.\n"
        f"{files_block}"
        f"\n=== Existing case state ===\n"
        f"{json.dumps(existing, indent=2, ensure_ascii=False)}"
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def run(state: CaseState, turn: TurnInput) -> A1Output:
    """Run the A1 Evidence Analyst for one turn.

    Parameters
    ----------
    state : CaseState
        Current case state at version N-1 (a snapshot; A0 passes this in).
    turn  : TurnInput
        New user input + attachment file paths.

    Returns
    -------
    A1Output
        New and updated sources, claims, and open questions.
        A0 merges these into CaseState by ID and validates the result.

    Raises
    ------
    src.llm.LLMError (and subclasses LLMRefusal, LLMTruncated, LLMOutputError)
        Callers should catch LLMError; A0 wraps it in TurnResult.error.
    """
    content: list[dict] = [file_block(p) for p in turn.attachments]
    content.append({"type": "text", "text": _build_context_block(state, turn.attachments) + "\n\n" + turn.user_text})

    out = call_structured(
        "A1",
        load_prompt("a1_evidence"),
        content,
        A1Output,
        "high",
        case_id=state.case_id,
        check=lambda out: [
            f"unknown KB id {i}"
            for i in unknown_kb_ids([s for c in out.claims for s in c.source_ids])
        ],
    )
    return _post_process(state, turn, out)


# ---------------------------------------------------------------------------
# Post-processing: fields fixed in code, whatever the model wrote
# ---------------------------------------------------------------------------

_PRODUCT_PCX = re.compile(r"\bPCX[\s-]?100\b|\bPower\s*Charge\s*X\b", re.I)
_MARKETS = {"germany": "DE", "deutschland": "DE", "italy": "IT", "italia": "IT", "france": "FR"}
_MARKET_WORD = re.compile(r"\b(" + "|".join(_MARKETS) + r")\b", re.I)


def _post_process(state: CaseState, turn: TurnInput, out: A1Output) -> A1Output:
    _normalise_codes(out)
    _link_attachment_files(state, turn, out)
    _register_cited_kb(state, out)
    return _stamp_source_versions(state, out)


def _normalise_codes(out: A1Output) -> None:
    """product -> "PCX-100", market country names -> ISO codes (only IT/DE/FR are ACME markets)."""
    for c in out.claims:
        if c.product and _PRODUCT_PCX.search(c.product) and "travelplug" not in c.product.lower():
            c.product = "PCX-100"
        if c.market:
            c.market = _MARKET_WORD.sub(lambda m: _MARKETS[m.group(1).lower()], c.market)


def _link_attachment_files(state: CaseState, turn: TurnInput, out: A1Output) -> None:
    """Give each new user_upload source the exact attachment path (exact > same file name > order)."""
    paths = list(turn.attachments)
    if not paths:
        return
    existing = {s.source_id for s in state.sources}
    uploads = [s for s in out.sources if s.origin == "user_upload" and s.source_id not in existing]
    free = [p for p in paths if p not in {s.file for s in uploads}]
    unlinked = []
    for s in uploads:
        if s.file in paths:
            continue
        name = Path(s.file).name if s.file else None
        match = next((p for p in free if name and Path(p).name == name), None)
        if match:
            s.file = match
            free.remove(match)
        else:
            unlinked.append(s)
    for s, p in zip(unlinked, free):
        s.file = p


def _register_cited_kb(state: CaseState, out: A1Output) -> None:
    """KB files cited by claims become sources (registry entry, never the model's version of it)."""
    have = {s.source_id for s in state.sources}
    out.sources = [kb_source(s.source_id, state.version) if s.source_id in SOURCE_REGISTRY else s
                   for s in out.sources]
    have |= {s.source_id for s in out.sources}
    cited = [i for c in out.claims for i in (*c.source_ids, *(x for h in c.change_history for x in h.source_ids))]
    for i in dict.fromkeys(cited):
        if i in SOURCE_REGISTRY and i not in have:
            out.sources.append(kb_source(i, state.version))
            have.add(i)


def _stamp_source_versions(state: CaseState, out: A1Output) -> A1Output:
    """Set added_in_version in code, not by the model (A3 uses it to find this turn's evidence).

    New source -> state.version (the version A0 is building); existing source -> its old value.
    """
    old = {s.source_id: s.added_in_version for s in state.sources}
    out.sources = [
        s.model_copy(update={"added_in_version": old.get(s.source_id, state.version)})
        for s in out.sources
    ]
    return out
