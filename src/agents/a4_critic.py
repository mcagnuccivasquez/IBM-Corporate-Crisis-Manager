"""A4 Critic & Outlook agent (agents/A4_critic_outlook.md).

Two steps:
1. Free pre-pass  — `src/report/checks.check_other_agents` runs on the full state
   without an LLM call.  Every hit is turned into a QAIssue before the LLM sees the state.
2. LLM review     — Sonnet 5.5 audits grounding (G1–G3), traps (T1–T12) and method
   consistency (M1–M6), and projects the Outlook.

Pre-pass rule mapping (from the director message, 2026-11-24):
  - ACT-xxx prefix  → target A3
  - stakeholder …   → target A3
  - … impact …      → target A2
  - outlook …       → target A4 (self; own text)
  - ALL hits        → blocking=False (the LLM decides; pre-pass issues are candidates only)
"""

from __future__ import annotations

import json
import re

from src.contracts import (
    A4Output,
    AgentId,
    CaseState,
    Outlook,
    QA,
    QAIssue,
    QAVerdict,
    TurnInput,
)
from src.llm import call_structured, load_prompt
from src.report.checks import check_other_agents


# ------------------------------------------------------------------ pre-pass


def _prepass_issues(state: CaseState) -> list[QAIssue]:
    """Run check_other_agents; map each hit to a QAIssue.

    All hits are non-blocking: they are automatic candidates and can be false alarms
    (e.g. a quoted banned phrase vs. an asserted one). The LLM review decides whether
    each one is actually blocking (see T11 in the prompt).
    """
    hits = check_other_agents(state.model_dump(mode="json"))
    issues: list[QAIssue] = []
    for hit in hits:
        # Determine owning agent and item_id from the label prefix
        label = hit.split(":")[0].strip()  # e.g. "ACT-002 what_it_does" / "outlook assumptions 1"
        target, item_id = _map_label(label)

        issues.append(
            QAIssue(
                target=target,
                item_id=item_id,
                problem=hit,
                fix_hint=(
                    "Remove or replace the flagged text. See src/report/checks.py for the rule."
                ),
                blocking=False,
            )
        )
    return issues


_ITEM_ID = re.compile(r"^(C-\d{3,}|ACT-\d{3,}|U-\d{2,}|KB-\d{2})$")


def _id_or_none(issue: QAIssue) -> QAIssue:
    """item_id must be a claim/action/source ID; a field path ("risk.floors_applied") moves into
    the problem text (live S1 run: A0 logged each one as an unknown item)."""
    if issue.item_id is None or _ITEM_ID.match(issue.item_id):
        return issue
    return issue.model_copy(update={"item_id": None, "problem": f"[{issue.item_id}] {issue.problem}"})


def _map_label(label: str) -> tuple[AgentId, str | None]:
    """Return (target agent, item_id or None) from a checks.py label prefix."""
    upper = label.upper()
    if upper.startswith("ACT-"):
        # e.g. "ACT-002 what_it_does" → A3, item_id=ACT-002
        item_id = label.split()[0]
        return "A3", item_id
    if "STAKEHOLDER" in upper:
        return "A3", None
    if "IMPACT" in upper:
        return "A2", None
    if "OUTLOOK" in upper:
        return "A4", None
    # Fallback: ownership unclear → A3 (most text comes from A3)
    return "A3", None


# ------------------------------------------------------------------ main entry point


def a4(state: CaseState, turn: TurnInput) -> A4Output:
    """Run A4 Critic & Outlook.

    1. Free pre-pass with check_other_agents (all hits non-blocking — LLM decides).
    2. Always call the LLM for the full audit and outlook.
    3. Merge pre-pass issues into the LLM result (deduplicate by problem text).
    """
    prepass = _prepass_issues(state)

    # Build user content for the LLM
    prev_qa_summary = ""
    if prepass:
        lines = [
            f"  - [candidate] target={i.target} item_id={i.item_id or 'none'} | {i.problem}"
            for i in prepass
        ]
        prev_qa_summary = (
            "\n\n<pre_pass_issues>\n"
            "The following issues were found by the automated pre-pass before your review.\n"
            "They are automatic candidates and can be false alarms — for example, a quoted banned\n"
            "phrase vs. one that is actually asserted. For each one, judge whether the text truly\n"
            "asserts the phrase or exposes personal data in wording meant for the public (a poster's\n"
            "social handle is allowed in the internal report, D-016).\n"
            "- If you confirm a candidate as a real problem, report it as your OWN blocking issue\n"
            "  with the same target and item_id shown below (it then replaces the candidate).\n"
            "- If it is a false alarm, ignore it: do not repeat or rephrase it. Unconfirmed\n"
            "  candidates are appended automatically as non-blocking notes.\n"
            + "\n".join(lines)
            + "\n</pre_pass_issues>"
        )

    state_json = state.model_dump_json(indent=2)
    user_content = (
        f"<case_state>\n{state_json}\n</case_state>"
        + prev_qa_summary
    )

    llm_output: A4Output = call_structured(
        agent="A4",
        system_prompt=load_prompt("a4_critic"),
        user_content=user_content,
        output_model=A4Output,
        effort="high",
        case_id=state.case_id,
    )

    llm_output.qa.issues = [_id_or_none(i) for i in llm_output.qa.issues]

    # Merge: add pre-pass issues not already covered by the LLM output.
    # A pre-pass issue is considered covered when the LLM returned an issue with the
    # same (target, item_id) pair *and* item_id is not None — that means the LLM
    # confirmed the candidate as its own blocking issue.  Also skip exact problem-text
    # duplicates as before.
    llm_keyed: set[tuple[str, str]] = {
        (i.target, i.item_id)
        for i in llm_output.qa.issues
        if i.item_id is not None
    }
    existing_problems = {i.problem for i in llm_output.qa.issues}
    extra = [
        i for i in prepass
        if i.problem not in existing_problems
        and not (i.item_id is not None and (i.target, i.item_id) in llm_keyed)
    ]
    merged_issues = llm_output.qa.issues + extra

    # Re-evaluate verdict: any blocking issue → REVISE (corrects LLM if it said PASS with blocking issues)
    correct_verdict: QAVerdict = (
        "REVISE" if any(i.blocking for i in merged_issues) else "PASS"
    )
    if extra or correct_verdict != llm_output.qa.verdict:
        llm_output = A4Output(
            qa=QA(verdict=correct_verdict, issues=merged_issues),
            outlook=llm_output.outlook,
            reopen_conditions=llm_output.reopen_conditions,
        )

    return llm_output


# Pipeline entry point (src/pipeline.py REAL_AGENTS expects "run")
run = a4
