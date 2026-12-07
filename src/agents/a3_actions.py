"""A3 Action Planner: the action register and the stakeholder map.

Pipeline interface (src/pipeline.py): run(state, turn) -> A3Output, with only NEW or
CHANGED actions as full Action objects (A0 merges by ID, never deletes) and the full
current stakeholder list. The pipeline computes closure.open_actions itself on CLOSE.

Design (Serdar, 2026-11-23): the LLM returns a short PLAN (new actions, changes to
existing actions, stakeholders); CODE builds the Action records. So IDs always continue
the numbering (never reused), every status change gets a status_history entry for this
version with the reason, earlier history is always kept, and status == last entry.

Checks (agreed with Serdar):
- HARD (one retry inside llm.call_structured, then warning): owner/approver not in the
  KB-02 contact sheet; source IDs that do not exist; unknown action IDs in changes;
  invalid actions (e.g. verified without result evidence); banned phrases / personal
  data in A3's texts (src/report/checks.py); focus_related missing when a focus is set.
- SOFT (warning only): a High/Critical domain without an action or a "no action, because";
  a major decision with < 2 options or not exactly one chosen; recall/withdrawal/large
  remedy without the CEO as approver; injury/authority/personal-data action without
  Sophie Laurent (Legal/DPO).
Warnings are logged (A3Output has no warnings field yet: proposed to the director).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Literal

from pydantic import BaseModel, ValidationError

from src.contracts import A3Output, Action, CaseState, Domain, Priority, Stakeholder, StakeholderType, TurnInput
from src.kb import SOURCE_REGISTRY
from src.llm import LLMError, LLMOutputError, call_structured, load_prompt
from src.report.checks import find_banned_phrases, find_handles_in_public_drafts, find_personal_data

log = logging.getLogger(__name__)

# KB-02 (Operations contact sheet, 20 Oct 2026): the only people who may own or approve actions.
ACME_STAFF = ("Elena Rossi", "Daniel Moretti", "Maya Chen", "Luca Ferri", "Tom Weber",
              "Aisha Khan", "Sophie Laurent", "Anna Keller", "Marco Bianchi")
CEO = "Daniel Moretti"
LEGAL_DPO = "Sophie Laurent"

_MAJOR = re.compile(r"\b(hold|recall\w*|withdraw\w*|replace\w*|refund\w*|statement|press|announc\w*|notif\w*)\b", re.I)
_LARGE_REMEDY = re.compile(r"\b(recall\w*|withdraw\w*|replacement\s+program\w*|replace\s+(all|every)|large\s+remed\w*)\b", re.I)
_NO_PRECEDENT = re.compile(r"\bno\s+(?:ACME\s+)?precedent\b|\bgeneral\s+knowledge\b", re.I)
# Status state machine (session 6): forward moves only. The user may report a step done directly
# (proposed -> completed, S1 turn 3); dropped/verified are final. "verified" has its own rule
# (verify_allowed below, session 7).
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"approved", "in_progress", "completed", "dropped"},
    "approved": {"in_progress", "completed", "dropped"},
    "in_progress": {"completed", "dropped"},
    "completed": {"verified_effective", "verified_ineffective"},
    "verified_effective": set(),
    "verified_ineffective": set(),
    "dropped": set(),
}


def transition_allowed(old: str, new: str) -> bool:
    return new == old or new in ALLOWED_TRANSITIONS.get(old, set())


# Session 7 (D-021, decided by Serdar after the live S1 run): verified_* needs the action to have
# been under way BEFORE this version: 'completed' (the normal path), or 'approved' / 'in_progress'
# when the team reports in one message that it is in place AND working ("the hold is holding, no
# new reports in 5 days"); code then records '-> completed' first, so the history shows both steps.
# Never for a new or merely proposed action. Judged on the status before this version, so an A4
# revise run cannot verify an action that its first run completed in the same version.
VERIFY_FROM = ("approved", "in_progress", "completed")


def status_before(action: Action | None, version: int) -> str | None:
    """The action's status at the end of the previous version (None = new in this version)."""
    if action is None:
        return None
    earlier = [h for h in action.status_history if h.version < version]
    return earlier[-1].to if earlier else None


def verify_allowed(old: Action | None, version: int) -> bool:
    return old is not None and old.status in VERIFY_FROM and status_before(old, version) in VERIFY_FROM


def _moved_this_version(a: Action, version: int) -> bool:
    """A real status move recorded in this version, also by an earlier A3 run of the same version
    (A4 revise): not a revision (same status in and out) and not a new 'proposed' action."""
    return any(h.version == version and h.to != (h.from_ or "proposed") for h in a.status_history)


_CONTAIN = re.compile(r"\b(hold|recall\w*|withdraw\w*|quarantin\w*|stop[\s-]+(?:all\s+)?(?:shipments?|sales?|deliver\w*))\b", re.I)
# D-020 / D-021 wording (session 7). The model must quote or paraphrase the user in `reason`.
_DONE = re.compile(r"\b(?:done|finished|completed|went live|in place|(?:is|are|was|were|been)\s+(?:now\s+)?"
                   r"(?:held|live|sent|contacted|published|briefed|informed|set up|implemented|carried out))\b", re.I)
_NOT_DONE = re.compile(r"\b(?:not|yet to|pending|partially|being set up|being prepared|will be|to be)\b", re.I)
_EFFECT_OVER_TIME = re.compile(
    r"\b(?:is|are)\s+(?:still\s+)?holding\b"
    r"|\bno\s+(?:new|further)\b[^.;]{0,80}?\b(?:in|for|over|during)\s+the\s+(?:past|last)\s+"
    r"(?:\d+|a|one|two|three|four|five|six|seven|several)\s+(?:days?|weeks?)\b"
    r"|\bback\s+to\s+(?:baseline|normal)\b", re.I)
_COMMUNICATE = re.compile(r"\b(statement|reply|respond\w*|post|press|notice|announc\w*|acknowledg\w*|clarification)\b", re.I)
_PUBLIC = re.compile(r"\b(public|social|press|media|statement|announc\w*|post)\b", re.I)
_P1_TIMING = re.compile(r"\b(now|immediate\w*|today|hours?|24\s*h|within\s+24|asap)\b", re.I)
_LEGAL = re.compile(r"\b(injur\w*|authorit\w*|regulator\w*|notif\w*|personal\s+data|GDPR|breach)\b", re.I)


# ---------------------------------------------------------------- what the LLM returns (a plan)
# Session 4 (live API, Matteo): the API compiles this schema into a grammar and rejected the
# first version as "too large" (31 optional + 15 nullable fields). So: EVERY field required,
# NO nullable fields. "None / unchanged" is written as "" (text), [] (list) or "unchanged".
# tests/test_a3_actions.py guards this offline.

class PlanOption(BaseModel):
    option: str
    pros: str
    cons: str
    chosen: bool


class PlanStakeholder(BaseModel):
    name: str
    type: StakeholderType
    interest: str
    impact: str
    acme_contact: str  # "" = none


class NewAction(BaseModel):
    title: str
    what_it_does: str
    owner: str
    approver: str  # "" = none
    timing: str
    priority: Priority
    focus_related: bool  # ignored (stored as null) when the case has no focus
    domains: list[Domain]
    options_considered: list[PlanOption]
    basis_source_ids: list[str]
    expected_effect: str
    # Usually "proposed". Another status only if the user reported it (decision 2026-11-23).
    initial_status: Literal["proposed", "approved", "in_progress", "completed"]
    result_evidence_source_ids: list[str]
    reason: str


class ActionChange(BaseModel):
    action_id: str
    reason: str
    new_status: Literal["unchanged", "proposed", "approved", "in_progress", "completed",
                        "verified_effective", "verified_ineffective", "dropped"]
    result_evidence_source_ids: list[str]  # [] = none added
    # revisions: "" / [] / "unchanged" = keep the current value
    title: str
    what_it_does: str
    owner: str
    approver: str
    timing: str
    priority: Literal["unchanged", "P1", "P2", "P3"]
    focus_related: Literal["unchanged", "true", "false"]
    domains: list[Domain]
    options_considered: list[PlanOption]
    basis_source_ids: list[str]
    expected_effect: str


class A3Plan(BaseModel):
    new_actions: list[NewAction]
    changes: list[ActionChange]
    stakeholders: list[PlanStakeholder]
    no_action_reasons: list[str]
    no_change_reason: str  # session 6: "" when the plan changes; else why this turn needs no change


_TEXT_FIELDS = ("title", "what_it_does", "owner", "approver", "timing", "expected_effect")
_LIST_FIELDS = ("domains", "options_considered", "basis_source_ids")


def contract_stakeholders(plan: A3Plan) -> list[Stakeholder]:
    """Plan stakeholders -> contract Stakeholder ("" contact -> None)."""
    return [Stakeholder(name=s.name, type=s.type, interest=s.interest, impact=s.impact,
                        acme_contact=s.acme_contact.strip() or None) for s in plan.stakeholders]


# ---------------------------------------------------------------- code builds the actions

def _next_number(state: CaseState) -> int:
    nums = [int(a.action_id.split("-")[1]) for a in state.actions]
    return max(nums, default=0) + 1


def assemble(plan: A3Plan, state: CaseState) -> tuple[list[Action], list[str]]:
    """Turn the plan into Action records. Invalid items are skipped and reported."""
    v = state.version
    problems: list[str] = []
    actions: list[Action] = []
    n = _next_number(state)

    for i, new in enumerate(plan.new_actions, start=1):
        if not new.reason.strip():
            problems.append(f"new action {i} ('{new.title}') needs a reason")
            continue
        data = new.model_dump(exclude={"initial_status", "reason"})
        data.update(
            action_id=f"ACT-{n:03d}",
            approver=new.approver.strip() or None,
            status=new.initial_status,
            status_history=[{"version": v, "from": None, "to": new.initial_status, "reason": new.reason}],
        )
        if not state.focus:
            data["focus_related"] = None
        try:
            actions.append(Action.model_validate(data))
            n += 1
        except ValidationError as e:
            problems.append(f"new action {i} ('{new.title}') is invalid: {_short(e)}")

    seen: set[str] = set()
    for ch in plan.changes:
        old = state.action(ch.action_id)
        if old is None:
            problems.append(f"change refers to {ch.action_id}, which is not in the action register")
            continue
        if ch.action_id in seen:
            problems.append(f"{ch.action_id} is changed twice; merge the changes into one")
            continue
        seen.add(ch.action_id)
        if not ch.reason.strip():
            problems.append(f"change to {ch.action_id} needs a reason")
            continue
        data = old.model_dump(mode="json")
        for key in _TEXT_FIELDS:  # "" = unchanged
            if getattr(ch, key).strip():
                data[key] = getattr(ch, key).strip()
        for key in _LIST_FIELDS:  # [] = unchanged
            value = getattr(ch, key)
            if value:
                data[key] = [o.model_dump() for o in value] if key == "options_considered" else value
        if ch.priority != "unchanged":
            data["priority"] = ch.priority
        if ch.focus_related != "unchanged":
            data["focus_related"] = ch.focus_related == "true"
        if not state.focus:
            data["focus_related"] = None
        data["result_evidence_source_ids"] = list(dict.fromkeys(data["result_evidence_source_ids"] + ch.result_evidence_source_ids))
        if ch.new_status != "unchanged" and ch.new_status != old.status:
            data["status"] = ch.new_status
            entries, frm = [], old.status
            if ch.new_status.startswith("verified") and old.status in ("approved", "in_progress"):
                # Session 7 (D-021): in place and working, reported in one message: record both steps
                entries.append({"version": v, "from": old.status, "to": "completed",
                                "reason": f"Completed (reported together with its result): {ch.reason}"})
                frm = "completed"
            entries.append({"version": v, "from": frm, "to": ch.new_status, "reason": ch.reason})
            data["status_history"] = data["status_history"] + entries
        else:
            # Session 6: a revision without a status change keeps its reason in the history too
            # (same status in and out), so every change between versions has a reason.
            before = old.model_dump(mode="json")
            revised = [k for k in (*_TEXT_FIELDS, *_LIST_FIELDS, "priority", "result_evidence_source_ids") if data[k] != before[k]]
            if revised:
                data["status_history"] = data["status_history"] + [
                    {"version": v, "from": old.status, "to": old.status,
                     "reason": f"Revised ({', '.join(revised)}): {ch.reason}"}]
        try:
            actions.append(Action.model_validate(data))
        except ValidationError as e:
            problems.append(f"change to {ch.action_id} is invalid: {_short(e)}")
    return actions, problems


def _short(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:3])


# ---------------------------------------------------------------- checks

def _texts(actions: list[Action], stakeholders: list[PlanStakeholder]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for a in actions:
        for key in ("title", "what_it_does", "expected_effect"):
            texts[f"{a.action_id} {key}"] = getattr(a, key)
        for k, o in enumerate(a.options_considered, start=1):
            texts[f"{a.action_id} option {k}"] = f"{o.option} | {o.pros} | {o.cons}"
    for s in stakeholders:
        texts[f"stakeholder '{s.name}'"] = f"{s.name} | {s.interest} | {s.impact}"
    return texts


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


_STOP = {"the", "a", "an", "and", "or", "of", "on", "in", "to", "for", "with", "at", "by", "from", "about",
         "into", "its", "their", "all", "any", "new", "up"}


def _title_words(title: str) -> set[str]:
    """Significant words of a title; codes like 'pcx-2609-b' stay one word, so batch A and B differ."""
    return {w for w in re.split(r"[^a-z0-9-]+", title.lower()) if w.strip("-") and w not in _STOP}


def _near_duplicate(new_title: str, existing: list[Action]) -> Action | None:
    """Session 5 (Matteo): the user reports progress in plain words; A3 must update the existing
    action instead of adding a copy. A new title whose significant words are (almost) all in an
    existing live action's title counts as a duplicate."""
    new = _title_words(new_title)
    for a in existing:
        old = _title_words(a.title)
        common = new & old
        if len(common) >= 3 and len(common) / min(len(new), len(old)) >= 0.75:
            return a
    return None


def _this_turn_sources(state: CaseState) -> set[str]:
    """Evidence A1 registered for this turn's message (A3 runs after A1), not KB files."""
    return {s.source_id for s in state.sources
            if s.added_in_version == state.version and s.source_id not in SOURCE_REGISTRY}


_PROGRESS = re.compile(r"\b(done|completed?|finished|is live|went live|published|contacted|approved|in place|"
                       r"held|holding|implemented|carried out|retrieved|tested|sent|briefed|signed off)\b", re.I)


def _substantive(a: Action, state: CaseState) -> bool:
    """New, or changed in more than the focus flag."""
    old = state.action(a.action_id)
    if old is None:
        return True
    keep = lambda x: {k: v for k, v in x.model_dump(mode="json").items() if k != "focus_related"}
    return keep(a) != keep(old)


def _category(source_id: str, state: CaseState) -> str | None:
    s = next((x for x in state.sources if x.source_id == source_id), None)
    if s is not None:
        return s.category
    kb = SOURCE_REGISTRY.get(source_id)
    return kb.category if kb else None


def _is_staff(person: str | None) -> bool:
    return bool(person) and any(name in person for name in ACME_STAFF)


def _status_changed(a: Action, state: CaseState) -> bool:
    old = state.action(a.action_id)
    return a.status != (old.status if old else "proposed")


def _user_reported_something(turn: TurnInput | None, state: CaseState) -> bool:
    t = turn or state.turn_input
    return bool(t and ((t.user_text or "").strip() or t.attachments))


def hard_problems(plan: A3Plan, state: CaseState, actions: list[Action], assemble_problems: list[str],
                  turn: TurnInput | None = None) -> list[str]:
    problems = list(assemble_problems)
    registered = {s.source_id for s in state.sources}
    reported = _user_reported_something(turn, state)
    for a in actions:
        # Spec rule 7 (session 3): a status moves only on a fact the user reported in this turn.
        if _status_changed(a, state) and not reported:
            problems.append(f"{a.action_id}: status set to '{a.status}' but the user reported nothing in this turn "
                            "(status changes need a user-reported fact)")
        # Spec rule 4 / R10: every action says what it does.
        if not a.title.strip() or not a.what_it_does.strip():
            problems.append(f"{a.action_id}: title and what_it_does must not be empty")
        if not _is_staff(a.owner):
            problems.append(f"{a.action_id}: owner '{a.owner}' is not on the ACME contact sheet (KB-02)")
        if a.approver and not _is_staff(a.approver):
            problems.append(f"{a.action_id}: approver '{a.approver}' is not on the ACME contact sheet (KB-02)")
        bad_basis = [i for i in a.basis_source_ids if i not in registered and i not in SOURCE_REGISTRY]
        if bad_basis:
            problems.append(f"{a.action_id}: basis_source_ids not found: {', '.join(bad_basis)}")
        # Result evidence = evidence about THIS incident (registered, not a KB background file):
        # a company file from before the incident cannot show that an action worked.
        bad_result = [i for i in a.result_evidence_source_ids if i not in registered or i in SOURCE_REGISTRY]
        if bad_result:
            problems.append(f"{a.action_id}: result_evidence_source_ids must be registered evidence about this "
                            f"incident (not KB files); not valid: {', '.join(bad_result)}")
    # Duplicates (e.g. on an A4 revise run, the first run's actions are already in the register;
    # session 5: in later turns the user reports progress on existing actions in plain words)
    existing_titles = {_norm(a.title): a.action_id for a in state.actions}
    live_existing = [a for a in state.actions if a.status != "dropped"]
    for a in actions:
        if state.action(a.action_id) is not None:
            continue
        if _norm(a.title) in existing_titles:
            problems.append(f"new action '{a.title}' is already in the register as {existing_titles[_norm(a.title)]}; "
                            "put the update in `changes` instead")
        elif (dup := _near_duplicate(a.title, live_existing)) is not None:
            problems.append(f"new action '{a.title}' looks like {dup.action_id} ('{dup.title}'); if it is the same "
                            f"action, update {dup.action_id} in `changes` instead of adding a copy")
    # Session 5 (Matteo): every status change cites the evidence of this turn, and
    # "verified" only follows "completed" from an earlier version (else A4 flags M5, F4 drops risk).
    this_turn = _this_turn_sources(state)
    for a in actions:
        if not _status_changed(a, state):
            continue
        old = state.action(a.action_id)
        if a.status not in ("proposed", "dropped"):  # evidence for forward moves
            cited = set(a.result_evidence_source_ids)
            if this_turn and not cited & this_turn:
                problems.append(f"{a.action_id}: status changed to '{a.status}': cite this turn's evidence in "
                                f"result_evidence_source_ids ({', '.join(sorted(this_turn))})")
            elif not this_turn and not cited:
                problems.append(f"{a.action_id}: status changed to '{a.status}': cite the evidence (a registered "
                                "source about this incident) in result_evidence_source_ids")
        # state machine for every status change, including backward moves to proposed/dropped
        if old is not None and a.status not in ("verified_effective", "verified_ineffective") \
                and not transition_allowed(old.status, a.status):
            problems.append(f"{a.action_id}: status '{old.status}' -> '{a.status}' is not allowed "
                            f"(from '{old.status}': {', '.join(sorted(ALLOWED_TRANSITIONS[old.status])) or 'final status'})")
        if a.status in ("verified_effective", "verified_ineffective") and not verify_allowed(old, state.version):
            before = status_before(old, state.version) or "new in this version"
            problems.append(f"{a.action_id}: '{a.status}' needs the action to be under way before this version "
                            f"(approved, in progress or completed in an earlier version; it was '{before}') and the "
                            "team to report its result over time; use 'completed' for an action just reported done")
        # D-020 (session 7): what the team reports as done is 'completed', not 'in_progress'
        if a.status == "in_progress" and _status_changed(a, state):
            reason = a.status_history[-1].reason
            done = _DONE.search(reason)
            if done and not _NOT_DONE.search(reason):
                problems.append(f"{a.action_id}: moved to 'in_progress', but the reason says it is done ('{done.group(0)}'). "
                                "D-020: what the team reports as done, in place, sent, contacted or live is 'completed' "
                                "(a hold that is in place is completed even though it continues); 'in_progress' only "
                                "while it is still being set up")
    # D-021 (session 7): the team reports that a containment measure worked over time
    t = turn or state.turn_input
    effect = _EFFECT_OVER_TIME.search((t.user_text if t else "") or "")
    if effect:
        final = {a.action_id: a for a in state.actions} | {a.action_id: a for a in actions}
        contain = [a for a in final.values() if _CONTAIN.search(a.title)]
        verified_now = [a for a in contain if a.status.startswith("verified") and
                        any(h.version == state.version and h.to.startswith("verified") for h in a.status_history)]
        candidates = [a for a in contain if verify_allowed(state.action(a.action_id), state.version)
                      and a.status in VERIFY_FROM]
        if candidates and not verified_now:
            names = "; ".join(f"{a.action_id} '{a.title}' ({a.status})" for a in candidates)
            problems.append(f"the team reports a result over time ('{effect.group(0)}'), but no containment action became "
                            f"verified. D-021: set the containment action it refers to ({names}) to 'verified_effective' "
                            "(or 'verified_ineffective' if it did not work), citing this turn's source in "
                            "result_evidence_source_ids; leave an action unchanged only if the result is about something else")
    for s in plan.stakeholders:
        if s.acme_contact.strip() and not _is_staff(s.acme_contact):
            problems.append(f"stakeholder '{s.name}': acme_contact '{s.acme_contact}' is not on the ACME contact sheet (KB-02)")
    if state.focus:
        changed = {a.action_id: a for a in actions}
        final = [changed.get(a.action_id, a) for a in state.actions] + [a for a in actions if state.action(a.action_id) is None]
        missing = [a.action_id for a in final if a.focus_related is None and a.status != "dropped"]
        if missing:
            problems.append(f"the case has a focus ('{state.focus}'): set focus_related (true/false) for {', '.join(missing)}")
    data = state.model_dump(mode="json")
    texts = _texts(actions, plan.stakeholders)
    problems += find_banned_phrases(texts, data)
    problems += find_personal_data(texts)
    problems += find_handles_in_public_drafts(texts)  # D-016
    # Session 6 (S3 trap, R18): no hold/recall when no claim about the current incident stands
    # (all disproved or misleading, e.g. an old post re-shared as new).
    if state.claims and not any(c.status in ("confirmed", "unconfirmed") for c in state.claims):
        for a in actions:
            if state.action(a.action_id) is None and _CONTAIN.search(a.title):
                problems.append(f"{a.action_id}: containment ('{a.title}') without current evidence: every claim is "
                                "disproved or misleading; propose a factual clarification instead (no hold or recall)")
    return problems


def soft_problems(plan: A3Plan, state: CaseState, actions: list[Action]) -> list[str]:
    warnings: list[str] = []
    changed = {a.action_id: a for a in actions}
    final = [changed.get(a.action_id, a) for a in state.actions] + [a for a in actions if state.action(a.action_id) is None]
    live = [a for a in final if a.status != "dropped"]
    for domain in ("reputational", "economic", "legal_regulatory"):
        block = getattr(state.impacts, domain)
        if not block:
            continue
        high = (block.score or 0) >= 8 or any(f != "F4" for f in block.floor_triggers)
        medium = high or (block.score or 0) >= 4
        explained = any(domain.split("_")[0] in r.lower() for r in plan.no_action_reasons)
        covering = [a for a in live if domain in a.domains]
        if high and not explained and not covering:
            warnings.append(f"{domain} impact is High/Critical but no action covers it and no 'no action, because' was given")
        elif high and not explained and not any(a.priority == "P1" for a in covering):
            warnings.append(f"{domain} impact is High/Critical but no P1 action covers it")
        elif medium and not explained and not covering:
            warnings.append(f"{domain} impact is Medium but no action covers it and no 'no action, because' was given")
    for a in actions:
        if not _substantive(a, state):
            continue  # only focus_related changed: don't re-criticise the old content
        # Spec rule 3 (session 3): grounded in a precedent/policy, or labelled as having none.
        if not a.basis_source_ids and not _NO_PRECEDENT.search(a.what_it_does):
            warnings.append(f"{a.action_id}: no basis_source_ids and not labelled 'no precedent' / 'general knowledge'")
        if not a.expected_effect.strip():
            warnings.append(f"{a.action_id}: expected_effect is empty")
        # Heuristics look at the TITLE only: descriptions often contain drafting guidance
        # ("do not claim 'authorities contacted'") that would trigger false alarms.
        text = a.title
        people = f"{a.owner} {a.approver or ''} {a.title} {a.what_it_does}"
        if _MAJOR.search(text):
            chosen = sum(o.chosen for o in a.options_considered)
            if len(a.options_considered) < 2 or chosen != 1:
                warnings.append(f"{a.action_id}: major decision needs >= 2 options with exactly one chosen "
                                f"(has {len(a.options_considered)} options, {chosen} chosen)")
        if _LARGE_REMEDY.search(text) and CEO not in (a.approver or ""):
            warnings.append(f"{a.action_id}: recall/withdrawal/large remedy should have {CEO} (CEO) as approver (KB-12)")
        if _LEGAL.search(text) and LEGAL_DPO not in people:
            warnings.append(f"{a.action_id}: injury/authority/personal-data action should involve {LEGAL_DPO} (Legal/DPO)")
        # Session 6 (spec rules 3, 5, 6, 9)
        cats = [_category(i, state) for i in a.basis_source_ids]
        if a.priority == "P1" and cats and all(c == "informal_note" for c in cats) \
                and not re.search(r"\b(investigat\w*|check|verify|test|review)\b", a.title, re.I):
            warnings.append(f"{a.action_id}: P1 action based only on an informal note (KB-10 is not approved policy)")
        if _COMMUNICATE.search(text) and "DRAFT" not in a.what_it_does:
            warnings.append(f"{a.action_id}: communication action without a 'DRAFT – requires approval by …' text")
        if _COMMUNICATE.search(text) and _PUBLIC.search(f"{a.title} {a.what_it_does}") and "Elena Rossi" not in (a.approver or ""):
            warnings.append(f"{a.action_id}: public/media statement should have Elena Rossi (COO) as approver (KB-02, KB-10)")
        if a.priority == "P1" and a.status in ("proposed", "approved") and not _P1_TIMING.search(a.timing):
            warnings.append(f"{a.action_id}: P1 means now / within 24h, but timing is '{a.timing}'")
    if state.version <= 1 and not plan.stakeholders and not state.stakeholders:
        warnings.append("no stakeholder map in the first version")
    # Session 5 (Matteo): a short first plan (v1 had 13 actions, ~10,700 output tokens, timed out once).
    if len(plan.new_actions) > 7:
        warnings.append(f"{len(plan.new_actions)} new actions in one turn; aim for the 5-7 that matter now "
                        "(later turns can add more)")
    t = state.turn_input
    # Session 7: also counts moves made by an earlier A3 run of this version (A4 revise), which are
    # already in the register; without this the warning fired on every revise run.
    if t and _PROGRESS.search(t.user_text or "") and state.actions and \
            not any(_moved_this_version(a, state.version) for a in [*state.actions, *actions]):
        warnings.append("the user's message reports progress, but no action status changed; check the register "
                        "for the matching action")
    for r in plan.no_action_reasons:
        warnings.append(f"no action: {r}")
    return [w + " (automatic check; please review)" if not w.startswith("no action:") else w for w in warnings]


# ---------------------------------------------------------------- the LLM call

def _user_message(state: CaseState, turn: TurnInput | None) -> str:
    s = state.model_dump(mode="json")
    payload = {
        "case": {"case_id": s["case_id"], "version": s["version"], "status": s["status"], "focus": s.get("focus")},
        "this_turn": (turn.model_dump(mode="json") if turn else s.get("turn_input")),
        "risk": s.get("risk"),
        "impacts": s.get("impacts"),
        "claims": s.get("claims"),
        "sources": s.get("sources"),
        "action_register": s.get("actions"),
        "stakeholders": s.get("stakeholders"),
        "open_questions": s.get("open_questions"),
        "qa_issues_for_A3": [i for i in (s.get("qa") or {}).get("issues", []) if i.get("target") == "A3" and not i.get("resolved")],
        # session 5: what to cite in result_evidence_source_ids for a status change this turn
        "sources_registered_this_turn": sorted(_this_turn_sources(state)),
    }
    return ("Case data for the action plan (JSON). Changes and new actions are for version "
            f"{s['version']}.\n\n" + json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1))


def plan_actions(state: CaseState, turn: TurnInput | None = None, *, client=None) -> tuple[A3Output, list[str]]:
    """Return (A3Output, warnings)."""
    def check(plan: A3Plan) -> list[str]:
        actions, assembly = assemble(plan, state)
        return hard_problems(plan, state, actions, assembly, turn)

    try:
        plan = call_structured("A3", load_prompt("a3_actions"), _user_message(state, turn), A3Plan, "high",
                               case_id=state.case_id, check=check, client=client)
    except LLMOutputError as e:
        # Still wrong after the one retry: keep what is valid, report the rest.
        try:
            plan = A3Plan.model_validate_json(e.raw_text)
        except ValidationError:
            raise LLMError("A3", f"output invalid after one retry: {'; '.join(e.problems[:5])}") from e

    actions, assembly = assemble(plan, state)
    warnings = hard_problems(plan, state, actions, assembly, turn) + soft_problems(plan, state, actions)
    actions, fixed = finalize(actions, state)
    warnings += fixed
    if not actions:
        warnings.append(f"no change: {plan.no_change_reason.strip()}" if plan.no_change_reason.strip()
                        else "no action changed in this version and no reason was given (no_change_reason)")
    return A3Output(actions=actions, stakeholders=contract_stakeholders(plan)), warnings


def finalize(actions: list[Action], state: CaseState) -> tuple[list[Action], list[str]]:
    """Last line of defence after the one retry (session 6): never let an illegal status move or a
    reference to a source that doesn't exist reach the case. Reverts / removes, and says so."""
    registered = {s.source_id for s in state.sources}
    kept, notes = [], []
    for a in actions:
        old = state.action(a.action_id)
        if old is not None and a.status != old.status and (
                not verify_allowed(old, state.version) if a.status.startswith("verified")
                else not transition_allowed(old.status, a.status)):
            notes.append(f"{a.action_id}: status change '{old.status}' -> '{a.status}' not applied (not allowed)")
            continue  # the previous version of the action stays
        data = a.model_dump(mode="json")
        bad_basis = [i for i in data["basis_source_ids"] if i not in registered and i not in SOURCE_REGISTRY]
        bad_result = [i for i in data["result_evidence_source_ids"] if i not in registered or i in SOURCE_REGISTRY]
        if bad_basis or bad_result:
            data["basis_source_ids"] = [i for i in data["basis_source_ids"] if i not in bad_basis]
            data["result_evidence_source_ids"] = [i for i in data["result_evidence_source_ids"] if i not in bad_result]
            notes.append(f"{a.action_id}: removed unknown source IDs {', '.join(bad_basis + bad_result)}")
            try:
                a = Action.model_validate(data)
            except ValidationError as e:
                notes.append(f"{a.action_id}: change not applied after removing unknown sources ({_short(e)})")
                continue
        kept.append(a)
    return kept, notes


def run(state: CaseState, turn: TurnInput | None = None, *, client=None) -> A3Output:
    """Pipeline entry point. Warnings go into A3Output.warnings (D-015); A0 shows them as
    non-blocking QA notes. Session 6: if the AI call fails (timeout, API error, invalid twice),
    A3 keeps the previous plan unchanged and says so, instead of failing the whole version."""
    try:
        out, warnings = plan_actions(state, turn, client=client)
    except LLMError as e:
        log.error("A3 %s: %s", state.case_id, e)
        return A3Output(actions=[], stakeholders=[], warnings=[
            f"A3 failed ({e}); the previous action plan is kept unchanged in this version"])
    for w in warnings:
        log.warning("A3 %s: %s", state.case_id, w)
    out.warnings = warnings
    return out
