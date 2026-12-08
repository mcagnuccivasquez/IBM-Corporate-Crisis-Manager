"""Crisis Manager page: the chat (A0 spec §6). Opened from the top navigation in src/app.py.

Thin UI: every turn goes through src.pipeline.run_turn. The page shows the chat, the
per-agent progress, the report versions with PDF downloads, and the risk badge.
Chat history is stored per case in cases/<case_id>/chat.jsonl.

A turn runs in a background thread (ActiveRun in session_state) while the page polls its
steps. That is what makes the Stop button work (it sets the run's cancel event; run_turn
stops within a second and saves nothing), and a run keeps going if the user opens another
page meanwhile.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # this page can also be run on its own (tests)
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src import pipeline  # noqa: E402
from src.ui import theme, timeline  # noqa: E402

RISK_COLORS = {"Low": "green", "Medium": "yellow", "High": "orange", "Critical": "red"}
NEW_CASE = "➕ New case"
FILE_TYPES = ["pdf", "png", "jpg", "jpeg", "txt", "md"]

st.session_state.setdefault("case_id", None)
st.session_state.setdefault("pending", [])  # messages of a new case before it has an ID
st.session_state.setdefault("active_run", None)  # ActiveRun while a turn is running
POLL_S = 0.25


@dataclass
class ActiveRun:
    """One turn running in a background thread. The thread never calls Streamlit: it fills
    `steps`, saves the chat, and sets `result` last (that marks it done)."""
    case_id: str | None
    user_msg: dict
    pending: list
    cancel: threading.Event = field(default_factory=threading.Event)
    steps: list = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    bot_msg: dict | None = None
    result: pipeline.TurnResult | None = None


def _work(run: ActiveRun, text: str, paths: list[Path], tmp: str, use_stubs: bool) -> None:
    try:
        res = pipeline.run_turn(text, paths, run.case_id, use_stubs=use_stubs,
                                on_step=run.steps.append, cancel=run.cancel)
    except BaseException as e:  # noqa: BLE001 — run_turn never raises, but the page must not wait forever
        res = pipeline.TurnResult(run.case_id, 0, False, [], "Sorry, the analysis failed. No new report version was saved.",
                                  error=f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bot = {"role": "assistant", "content": ("⏹ " if res.cancelled else "") + res.reply,
           "version": res.version if res.new_version else None, "pdf_path": res.pdf_path,
           "error": res.error, "intents": res.intents, "stopped": res.cancelled}
    if res.case_id:  # saved here, so the turn is kept even if the user left the page
        for m in run.pending:  # a new case just got its ID: keep its first messages
            pipeline.append_chat(res.case_id, m)
        pipeline.append_chat(res.case_id, run.user_msg)
        pipeline.append_chat(res.case_id, bot)
    run.bot_msg = bot
    run.result = res


def start_run(text: str, files: list, case_id: str | None, use_stubs: bool) -> None:
    tmp = tempfile.mkdtemp(prefix="acme-upload-")
    paths = []
    for f in files:  # run_turn copies them into cases/<id>/inputs/
        p = Path(tmp) / Path(f.name).name
        p.write_bytes(f.getvalue())
        paths.append(p)
    user_msg = {"role": "user", "content": text or "(attachment)", "attachments": [f.name for f in files]}
    run = ActiveRun(case_id, user_msg, list(st.session_state.pending) if case_id is None else [])
    st.session_state.active_run = run
    threading.Thread(target=_work, args=(run, text, paths, tmp, use_stubs), daemon=True,
                     name=f"turn-{case_id or 'new'}").start()


def finish_run(run: ActiveRun, viewing: bool) -> None:
    """The thread is done: point the page at the case (if the user is still on it)."""
    st.session_state.active_run = None
    if not viewing:
        return
    if run.result.case_id:
        st.session_state.pending = []
        st.session_state.case_id = run.result.case_id
    else:
        st.session_state.pending += [run.user_msg, run.bot_msg]


def _elapsed(run: ActiveRun) -> str:
    s = int(time.monotonic() - run.started)
    return f"{s // 60}:{s % 60:02d}"


def risk_badge(level: str | None, label: str = "Risk") -> None:
    if level:
        st.badge(f"{label}: {level}", color=RISK_COLORS.get(level, "gray"))
    else:
        st.badge(f"{label}: not assessed yet", color="gray")


def pdf_download(pdf_path: str | None, key: str, label: str = "Download PDF") -> None:
    if not pdf_path:
        return
    path = Path(pdf_path) if Path(pdf_path).is_absolute() else ROOT / pdf_path
    if path.exists():
        st.download_button(label, data=path.read_bytes(), file_name=path.name, mime="application/pdf",
                           key=key, icon=":material/download:")


@st.dialog("Case timeline", width="large")
def timeline_dialog(case_id: str) -> None:
    timeline.render(case_id)


def show_message(msg: dict, idx: int) -> None:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("attachments"):
            st.caption("📎 " + ", ".join(msg["attachments"]))
        if msg.get("error"):
            with st.expander("Error details"):
                st.code(msg["error"])
        pdf_download(msg.get("pdf_path"), key=f"chat-pdf-{idx}", label=f"Download report v{msg.get('version')}")


# ---------------------------------------------------------------------------
# Sidebar: cases, versions, settings
# ---------------------------------------------------------------------------

with st.sidebar:
    st.subheader("Cases")
    st.caption("Drafts and recommends only: it never sends statements, notifications or recalls.")

    cases = pipeline.list_cases()
    options = [NEW_CASE] + cases
    current = st.session_state.case_id if st.session_state.case_id in cases else NEW_CASE
    choice = st.selectbox("Case", options, index=options.index(current))
    if choice != current:
        st.session_state.case_id = None if choice == NEW_CASE else choice
        st.session_state.pending = []
        st.rerun()

    case_id = st.session_state.case_id
    state = pipeline.load_state(case_id) if case_id else None
    if state:
        risk_badge(state.risk.level if state.risk else None)
        if state.risk:
            st.caption(f"Evidence confidence: {state.risk.evidence_confidence}")
        st.caption(f"Status: **{state.status}** · focus: {state.focus or 'none'}")
        if st.button("Case timeline", icon=":material/timeline:", use_container_width=True,
                     help="Risk level per version, what drove each change, and how the actions moved"):
            timeline_dialog(case_id)
        st.subheader("Report versions")
        for v in range(state.version, 0, -1):
            sv = pipeline.load_state(case_id, v)
            level = sv.risk.level if sv and sv.risk else "?"
            st.markdown(f"**v{v}** · {level}")
            pdf_download(sv.report.pdf_path if sv and sv.report else None, key=f"side-pdf-{v}", label=f"report_v{v}.pdf")

    st.divider()
    use_stubs = st.toggle("Stub agents (no API cost)", value=False,
                          help="Use fixture outputs for every agent. Off: real agents where they exist, stubs for the rest.")
    used = pipeline.load_agents(use_stubs).used
    with st.expander("Agents in use"):
        for slot, impl in used.items():
            st.markdown(f"- **{slot}**: {'stub' if impl == 'stub' else impl}")


# ---------------------------------------------------------------------------
# Main: chat
# ---------------------------------------------------------------------------

theme.eyebrow("Crisis Manager")
if case_id:
    st.header(f"{case_id}" + (" · closed" if state and state.status == "closed" else ""))
else:
    st.header("New case")
    st.markdown("Describe the incident and attach any evidence (screenshots, PDFs, text). "
                "The agents assess it and write **Report v1**. Later messages add evidence, report "
                "action updates, ask questions, or close the case.")

history = pipeline.load_chat(case_id) if case_id else st.session_state.pending
for i, msg in enumerate(history):
    show_message(msg, i)

run: ActiveRun | None = st.session_state.active_run
viewing = run is not None and run.case_id == case_id
if run is not None and run.result is not None and not viewing:
    finish_run(run, viewing=False)  # finished while the user was elsewhere; its chat is saved
    run = None
elif run is not None and not viewing:
    st.info(f"A run is in progress on **{run.case_id or 'a new case'}**. Open it in the sidebar to follow or stop it.",
            icon=":material/hourglass_top:")

prompt = st.chat_input("Describe new evidence, an action update, or ask a question…",
                       accept_file="multiple", file_type=FILE_TYPES, disabled=run is not None)

if prompt and run is None:
    start_run(getattr(prompt, "text", prompt) or "", list(getattr(prompt, "files", []) or []), case_id, use_stubs)
    st.rerun()

if run is not None and viewing:
    theme.page_ready()  # the page is drawn; the loop below may wait for minutes
    show_message(run.user_msg, len(history))
    with st.chat_message("assistant"):
        status_slot = st.container()
        if st.button("Stop run", key="stop-run", icon=":material/stop_circle:", disabled=run.cancel.is_set(),
                     help="Stop the agents now. Nothing is saved; the case stays as it was."):
            run.cancel.set()
            theme.show_html(theme.fill(theme.asset("stop_fx.html"), NONCE=str(time.time_ns())))
        with status_slot:
            label = "Stopping…" if run.cancel.is_set() else "Starting…"
            with st.status(label, expanded=True) as status:
                shown = 0
                while run.result is None:
                    for step in run.steps[shown:]:
                        status.write(f"⏳ {step}")
                    shown = len(run.steps)
                    now = "Stopping" if run.cancel.is_set() else (run.steps[-1] if run.steps else "Starting")
                    # updated every tick: it shows the time and lets a Stop click interrupt this loop
                    status.update(label=f"{now}… · {_elapsed(run)}", expanded=True)  # an update without it collapses the box
                    time.sleep(POLL_S)
                res = run.result
                if res.cancelled:
                    status.update(label="Run stopped · nothing saved", state="error", expanded=False)
                elif res.error:
                    status.update(label="Analysis failed", state="error", expanded=True)
                elif res.new_version:
                    status.update(label=f"Report v{res.version} ready", state="complete", expanded=False)
                else:
                    status.update(label="Answered (no new report version)", state="complete", expanded=False)
    finish_run(run, viewing=True)
    st.rerun()
