"""Streamlit UI, headless (streamlit.testing AppTest), stub agents only: no API cost."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src import pipeline

APP = str(Path(__file__).resolve().parent.parent / "src" / "ui" / "crisis_manager.py")
SITE = str(Path(__file__).resolve().parent.parent / "src" / "app.py")


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    return tmp_path


def _app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    at.toggle[0].set_value(True).run()  # stub agents
    return at


def test_empty_app_shows_new_case():
    at = _app()
    assert at.header[0].value == "New case"
    assert at.selectbox[0].value == "➕ New case"


def test_first_turn_creates_case_v1_and_chat_history(tmp_cases):
    at = _app()
    at.chat_input[0].set_value("Customers in Germany report PCX-100 chargers getting hot").run()
    assert not at.exception
    assert at.session_state.case_id == "CASE-001"
    assert (tmp_cases / "CASE-001" / "state_v1.json").exists()
    chat = pipeline.load_chat("CASE-001")
    assert [m["role"] for m in chat] == ["user", "assistant"]
    assert chat[1]["version"] == 1 and "Report v1" in chat[1]["content"]
    assert at.header[0].value == "CASE-001"
    sidebar_text = " ".join(m.value for m in at.sidebar.markdown)
    assert "Risk: High" in sidebar_text  # st.badge renders as markdown
    assert "**v1**" in sidebar_text


def test_question_turn_adds_no_version(tmp_cases):
    at = _app()
    at.chat_input[0].set_value("Customers in Germany report PCX-100 chargers getting hot").run()
    at.chat_input[0].set_value("Why is the risk High?").run()
    assert not at.exception
    assert sorted(p.name for p in (tmp_cases / "CASE-001").glob("state_v*.json")) == ["state_v1.json"]
    chat = pipeline.load_chat("CASE-001")
    assert len(chat) == 4 and chat[3]["version"] is None


def test_switching_back_to_new_case():
    at = _app()
    at.chat_input[0].set_value("Customers in Germany report PCX-100 chargers getting hot").run()
    at.selectbox[0].set_value("➕ New case").run()
    assert not at.exception
    assert at.session_state.case_id is None and at.header[0].value == "New case"


# ---------------------------------------------------------------------------
# Website pages around the chat (src/app.py navigation)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("page", ["home", "how_to", "workflow", "team"])
def test_site_pages_render(page):
    """Each custom page renders without an exception (HTML/JS is checked in the browser, not here)."""
    def script(page_name: str) -> None:
        from src.ui import pages
        getattr(pages, page_name)()

    at = AppTest.from_function(script, args=(page,), default_timeout=30).run()
    assert not at.exception


def test_site_entry_runs_and_shows_home():
    at = AppTest.from_file(SITE, default_timeout=30).run()
    assert not at.exception


def test_team_page_lists_all_members_and_linkedin_placeholders():
    from src.ui import pages

    html = "".join(pages._member_card(m, i) for i, m in enumerate(pages.TEAM))
    for name in ("Matteo", "Giacomo", "Junda", "Serdar", "Alibek"):
        assert name in html
    assert html.count("LinkedIn · coming soon") == sum(1 for m in pages.TEAM if not m["linkedin"])


def test_scripts_survive_the_html_sanitiser():
    """DOMPurify drops a <script> whose text has "<" + letter or "/"; theme armours every script."""
    import re

    from src.ui import theme

    html = theme._armor_scripts('<div></div><script>for(let i=0;i<5;i++){}; const s = "<span>·</span>";</script>')
    body = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    assert not re.search(r"<[\w/!]", body)
    assert "atob(" in body


def test_svgs_survive_the_html_sanitiser():
    """DOMPurify's HTML profile removes <svg>; theme stores each one in a data attribute and restores it."""
    from src.ui import theme

    html = theme._armor_scripts(theme._armor_svgs('<p>x</p><svg viewBox="0 0 1 1"><circle r="1"/></svg>'))
    assert "<svg" not in html and 'data-svg="' in html and html.count("<script>") == 1


def test_docker_image_keeps_the_stub_fixtures():
    """Stub mode reads tests/fixtures/stubs/ at runtime; the image must not drop it (Railway, 5 Dec)."""
    from pathlib import Path

    lines = [l.strip() for l in (Path(__file__).resolve().parent.parent / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    assert "tests/" not in lines and "tests" not in lines
    assert "!tests/fixtures/" in lines


def test_docker_image_keeps_the_scenarios():
    """The Test results page matches saved runs against tests/scenarios/; without it the public
    site showed "No saved scenario runs yet" after real S1/S2 runs (Railway, 9 Dec)."""
    from pathlib import Path

    from src import scorecard

    lines = [l.strip() for l in (Path(__file__).resolve().parent.parent / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    assert "!tests/scenarios/" in lines
    assert set(scorecard.scenario_messages()) == {"S1", "S2", "S3"}
