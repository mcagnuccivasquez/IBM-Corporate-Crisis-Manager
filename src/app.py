"""ACME Crisis Manager: the web app (Streamlit).

    streamlit run src/app.py
    (Windows, without activating the venv: .\\.venv\\Scripts\\python.exe -m streamlit run src/app.py)

Entry point: page setup, logo, global look and intro (src/ui/theme.py), and the top
navigation. Pages:
  Home · Crisis Manager (the chat, src/ui/crisis_manager.py) · How to use · Workflow ·
  Test results (scorecard, src/scorecard.py) · Team
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # `streamlit run src/app.py` puts src/ on the path, not the repo root
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.ui import pages, theme  # noqa: E402

logo = theme.logo_path()
st.set_page_config(page_title=theme.PRODUCT_NAME, page_icon=str(logo) if logo.exists() else "🛡️", layout="wide")
if logo.exists():
    st.logo(str(logo), size="large")
theme.apply_global()

nav = st.navigation(
    [
        st.Page(pages.home, title="Home", url_path="home", default=True),
        st.Page("ui/crisis_manager.py", title="Crisis Manager", url_path="crisis-manager"),
        st.Page(pages.how_to, title="How to use", url_path="how-to-use"),
        st.Page(pages.workflow, title="Workflow", url_path="workflow"),
        st.Page(pages.test_results, title="Test results", url_path="test-results"),
        st.Page(pages.team, title="Team", url_path="team"),
    ],
    position="top",
)
nav.run()
theme.page_ready()
