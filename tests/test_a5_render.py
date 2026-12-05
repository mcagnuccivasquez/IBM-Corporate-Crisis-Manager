"""Tests for the A5 report renderer (src/report/render.py), session 6 redesign.

Test cases (tests/a5_fixtures.py): v1 first assessment · v2 risk unchanged, action changes ·
v3 risk escalated, new evidence, a disproved claim, an action verified effective · v4 closing
version (risk lowered) · edge (40 claims, 25 actions, long strings, HTML in user text, Turkish,
empty lists). PDF tests skip cleanly if Chromium isn't installed.

Note: text extracted from a PDF can contain extra spaces where the font subset changes mid-word
(e.g. Turkish words), so PDF-text assertions use IDs and ASCII strings.

Run: python -m pytest tests/test_a5_render.py -v
"""

import asyncio
import re

import pytest

from src.contracts import CaseState
from src.report import render
from tests import a5_fixtures as F

SECTION_ORDER = ["1. Situation", "2. Evidence", "3. Risk and reasons", "4. Impacts", "5. Stakeholders",
                 "6. Action plan", "7. Changes since", "8. Open questions"]
APPENDICES = ["Appendix A · Sources cited", "Appendix B · Risk method", "Appendix C · Quality checks and history"]


@pytest.fixture(scope="module")
def chromium():
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Chromium not installed ({type(e).__name__}); run: python -m playwright install chromium")


@pytest.fixture(scope="module")
def pdfs(chromium, tmp_path_factory):
    """All five cases rendered once, with one browser."""
    out = tmp_path_factory.mktemp("a5pdf")
    paths = render.render_pdfs([(fn(), out / name / "report_v{}.pdf".format(fn().version)) for name, fn in F.ALL.items()])
    return dict(zip(F.ALL, paths))


def _text(pdf_path):
    import pymupdf
    return "\n".join(p.get_text() for p in pymupdf.open(pdf_path))


# ================================================================ view model (pure, no browser)

def test_view_counts_and_groups_v3():
    vm = render.build_view(F.v3())
    assert vm["evidence_counts"] == {"confirmed": 3, "unconfirmed": 0, "disproved_or_misleading": 2, "total": 5}
    assert [(s["stage"], s["count"]) for s in vm["action_pipeline"]] == [
        ("Proposed", 5), ("Approved", 2), ("Completed", 2), ("Verified effective", 1)]  # cumulative
    groups = {g["priority"]: [a["action_id"] for a in g["actions"]] for g in vm["action_groups"]}
    assert groups == {"P1": ["ACT-001", "ACT-002", "ACT-003"], "P2": ["ACT-005"], "P3": ["ACT-004"]}
    assert [a["action_id"] for a in vm["glance"]["p1"]] == ["ACT-001", "ACT-002", "ACT-003"]


@pytest.mark.parametrize("case, kind, text", [
    ("v1", "first", "First assessment"),
    ("v2", "unchanged", "Unchanged since v1"),
    ("v3", "escalated", "Escalated from High (v2)"),
    ("v4_closed", "lowered", "Lowered from Critical (v3)"),
])
def test_risk_trend(case, kind, text):
    assert render.build_view(F.ALL[case]())["risk"]["trend"] == {"kind": kind, "text": text}


def test_risk_scale_and_rail():
    vm = render.build_view(F.v4_closed())
    assert [(r["version"], r["level"], r["current"]) for r in vm["risk"]["rail"]] == [
        (1, "High", False), (2, "High", False), (3, "Critical", False), (4, "High", True)]
    scale = {s["level"]: (s["current"], s["previous"]) for s in vm["risk"]["scale"]}
    assert scale["High"] == (True, False) and scale["Critical"] == (False, True)
    assert vm["risk"]["confidence_level"] == 2  # medium -> 2 of 3 bars (rule 2)


def test_what_changed_has_reasons_and_is_capped():
    vm = render.build_view(F.v3())
    texts = [c["text"] for c in vm["changes"]]
    assert any(t.startswith("New evidence U-03") for t in texts)
    assert "C-001 unconfirmed → confirmed: Quality: one PCX-2609-B unit shut down above the 75 °C threshold" in texts
    assert any(t.startswith("C-005 new (disproved)") for t in texts)
    assert any(t.startswith("ACT-001 completed → verified_effective: User:") for t in texts)
    assert len(vm["glance"]["changes"]) == render.GLANCE_MAX_CHANGES
    assert vm["glance"]["changes_more"] == len(texts) - render.GLANCE_MAX_CHANGES


def test_revision_without_status_change_is_listed_as_revised():
    s = F.v2()
    a = s.action("ACT-003")
    a.status_history.append(a.status_history[-1].model_copy(update={
        "version": 2, "from_": "proposed", "to": "proposed", "reason": "Revised (priority): risk unchanged but media interest grew"}))
    texts = [c["text"] for c in render.build_view(s)["changes"]]
    assert "ACT-003 revised: Revised (priority): risk unchanged but media interest grew" in texts


def test_v1_has_no_changes_and_no_replaces():
    vm = render.build_view(F.v1())
    assert vm["replaces"] is None and vm["changes"] == []


def test_integrity_warnings_unknown_citation_and_version_gap():
    s = F.v3().model_dump(mode="json")
    s["actions"][0]["basis_source_ids"].append("U-99")
    s["changelog"] = [e for e in s["changelog"] if e["version"] != 2]
    warnings = render.integrity_warnings(s)
    assert "Cited but missing from the source register: U-99" in warnings
    assert "This version replaces v2, but the change log has no entry for v2" in warnings


def test_view_normalises_input_and_fails_loudly_on_bad_data():
    assert render.build_view(F.v1().model_dump(mode="json"))["case_id"] == "CASE-001"
    bad = F.v1().model_dump(mode="json")
    del bad["case_id"]
    with pytest.raises(Exception):
        render.build_view(bad)


def test_claim_change_label():
    assert render.claim_change_label({"first_seen_version": 2, "last_changed_version": 2}, 2) == "New in v2"
    assert render.claim_change_label({"first_seen_version": 1, "last_changed_version": 2}, 2) == "Changed in v2"
    assert render.claim_change_label({"first_seen_version": 1, "last_changed_version": 2}, 3) == "No change since v2"


def test_unknown_claim_status_is_an_error():
    with pytest.raises(ValueError):
        render.group_claims([{"claim_id": "C-9", "status": "probably"}])


def test_actions_sorted_by_priority_then_focus():
    actions = [{"action_id": "A", "priority": "P2", "focus_related": True}, {"action_id": "B", "priority": "P1", "focus_related": False},
               {"action_id": "C", "priority": "P1", "focus_related": True}, {"action_id": "D", "priority": "P3"}]
    assert [a["action_id"] for a in render.sort_actions(actions)] == ["C", "B", "A", "D"]


# ================================================================ HTML

def test_all_sections_in_order_and_closure_only_when_closed():
    for case in ("v1", "v4_closed"):
        html = render.render_html(F.ALL[case]())
        positions = [html.index(h) for h in SECTION_ORDER + APPENDICES]
        assert positions == sorted(positions), case
    assert "9. Case closure" not in render.render_html(F.v3())
    closed = render.render_html(F.v4_closed())
    assert closed.index("8. Open questions") < closed.index("9. Case closure") < closed.index("Appendix A")


def test_empty_sections_show_an_empty_state_line():
    html = render.render_html(F.edge())
    sec5 = html.split('id="sec-5"')[1].split('id="sec-6"')[0]
    sec8 = html.split('id="sec-8"')[1].split('id="app-a"')[0]
    assert 'class="empty">None reported' in sec5 and 'class="empty">None reported' in sec8
    assert "Not assessed in this version" in html  # economic impact missing in the edge case


def test_user_html_is_escaped():
    html = render.render_html(F.edge())
    assert "<script>" not in html and "<img src=x" not in html
    assert "&lt;script&gt;alert(" in html


def test_every_id_from_the_input_is_in_the_html():
    s = F.v3()
    html = render.render_html(s)
    for i in [c.claim_id for c in s.claims] + [a.action_id for a in s.actions] + [x.source_id for x in s.sources]:
        assert i in html, i


def test_every_link_has_a_target():
    html = render.render_html(F.v3())
    targets = set(re.findall(r'id="(ref-[^"]+|sec-\d|app-[abc])"', html))
    links = set(re.findall(r'href="#([^"]+)"', html))
    assert links <= targets, links - targets


def test_source_citations_carry_their_category():
    html = render.render_html(F.v3())
    assert re.search(r'href="#ref-KB-08">KB-08<span class="cat cat-historical_case">historical</span>', html)
    assert re.search(r'href="#ref-U-03">U-03<span class="cat cat-incident_evidence">current</span>', html)
    assert 'cat-informal_note">informal' in html  # KB-10


def test_citation_becomes_small_reference_and_unknown_is_marked():
    html = render.linkify("Smoke reported [C-001, U-01]. See [C-899].", {"C-001", "U-01"})
    assert '<sup class="cite"><a class="ref" href="#ref-C-001">C-001</a>' in html
    assert 'ref-unknown" title="unknown source">C-899' in html and 'href="#ref-C-899"' not in html


def test_real_kb_file_not_registered_is_not_struck_out():
    html = render.linkify("Do not reuse the #4471 explanation (KB-06).", set())
    assert '<span class="ref">KB-06<span class="cat cat-historical_case">historical</span></span>' in html


def test_linkify_escapes_html():
    assert "<script>" not in render.linkify("<script>x</script> C-001", {"C-001"})


def test_status_has_shape_and_word():
    html = render.render_html(F.v3())
    assert '<span class="status st-verified_effective"><span class="dot"></span>Verified effective</span>' in html
    assert '<span class="status st-completed"><span class="dot"></span>Completed</span>' in html


def test_risk_and_confidence_use_different_encodings():
    html = render.render_html(F.v3())
    assert 'class="riskband risk-critical"' in html             # colour (rule 1)
    assert '<span class="meter" aria-label="2 of 3">' in html     # bars (rule 2)


def test_case_data_warnings_from_a5_are_not_listed_twice():
    s = F.v3()
    s.report.narrative_warnings = ["Case data: Cited but missing from the source register: U-99", "word limit"]
    vm = render.build_view(s)
    assert vm["narrative_warnings"] == ["word limit"]


def test_safety_net_flags_other_agents_texts_without_changing_them():
    s = F.v1()
    s.action("ACT-003").what_it_does = "Statement says the authorities have been notified and asks R. Dubois to call."
    warnings = render.check_other_agents(s.model_dump(mode="json"))
    assert any("ACT-003 what_it_does: banned phrase 'authorities contacted'" in w for w in warnings)
    assert "the authorities have been notified" in render.render_html(s)


# ================================================================ PDF

def test_one_pdf_per_version_with_html_next_to_it(pdfs):
    for name, path in pdfs.items():
        assert path.name == f"report_v{F.ALL[name]().version}.pdf" and path.read_bytes()[:5] == b"%PDF-"
        assert path.with_suffix(".html").exists()


def test_never_overwrites_an_existing_version(pdfs):
    before = pdfs["v1"].read_bytes()
    with pytest.raises(FileExistsError):
        render.render_pdf(F.v1(), pdfs["v1"])
    assert pdfs["v1"].read_bytes() == before


@pytest.mark.parametrize("case", list(F.ALL))
def test_pdf_has_all_sections_in_order(pdfs, case):
    """Each heading is searched after the previous one (section 3 also mentions "Appendix B" in its text)."""
    text, pos = _text(pdfs[case]), 0
    for h in SECTION_ORDER + APPENDICES:
        found = text.find(h, pos)
        assert found != -1, f"{h!r} missing or out of order"
        pos = found + len(h)
    import pymupdf
    top = [t[1] for t in pymupdf.open(pdfs[case]).get_toc() if t[0] == 2]  # level 1 is the case ID
    expected = SECTION_ORDER[:7] + ["8. Open questions"] + (["9. Case closure"] if case == "v4_closed" else []) + APPENDICES
    assert len(top) == len(expected) and all(t.startswith(e) for t, e in zip(top, expected)), top


@pytest.mark.parametrize("case", list(F.ALL))
def test_pdf_contains_every_evidence_action_and_source_id(pdfs, case):
    s, text = F.ALL[case](), _text(pdfs[case])
    for i in [c.claim_id for c in s.claims] + [a.action_id for a in s.actions] + [x.source_id for x in s.sources if x.source_id in render.cited_source_ids(s.model_dump(mode="json"))]:
        assert i in text, i


@pytest.mark.parametrize("case, phrase", [
    ("v1", "First assessment"), ("v2", "Unchanged since v1"),
    ("v3", "Escalated from High (v2)"), ("v4_closed", "Lowered from Critical (v3)")])
def test_pdf_shows_the_risk_trend(pdfs, case, phrase):
    assert phrase in _text(pdfs[case])


def test_closing_pdf_has_remaining_risk_open_actions_and_reopen_conditions(pdfs):
    text = _text(pdfs["v4_closed"])
    assert "CASE CLOSED" in text and "9. Case closure" in text  # banner is uppercased by CSS
    assert "High (evidence confidence: medium)" in text
    assert all(i in text for i in ("ACT-003", "ACT-004", "ACT-005"))
    assert "Quality finds a defect in batch PCX-2609-A samples" in text


def test_fonts_embedded_metadata_and_bookmarks(pdfs):
    import pymupdf
    doc = pymupdf.open(pdfs["v3"])
    fonts = {f[3].split("+")[-1] for page in doc for f in page.get_fonts()}
    assert any(f.startswith("IBMPlexSans") for f in fonts) and any(f.startswith("IBMPlexSerif") for f in fonts)
    assert any(f.startswith("IBMPlexMono") for f in fonts)
    assert doc.metadata["title"] == "Crisis Management Report CASE-001 v3"
    assert doc.metadata["author"].startswith("ACME Crisis Manager")
    toc = [t[1] for t in doc.get_toc()]
    assert "6. Action plan" in toc and "Appendix A · Sources cited" in toc
    assert "Confirmed facts" in toc  # bookmark is the title only, not the explanation next to it


def test_footer_has_case_version_classification_and_page_numbers(pdfs):
    import pymupdf
    doc = pymupdf.open(pdfs["v3"])
    for n, page in enumerate(doc, 1):
        text = page.get_text()
        assert "CASE-001 · v3 · Internal · decision-support draft · Recommends only" in text
        assert f"Page {n} of {len(doc)}" in text


@pytest.mark.parametrize("case", list(F.ALL))
def test_only_the_bundled_plex_fonts_are_embedded(pdfs, case):
    """Same output on every machine: no system fallback font for the footer or for symbols
    (the session-6 check found Helvetica in the footer and fallbacks for ● ○ ✔ ▲ ▼)."""
    import pymupdf
    fonts = {f[3].split("+")[-1] for page in pymupdf.open(pdfs[case]) for f in page.get_fonts()}
    assert fonts and all(f.startswith("IBMPlex") for f in fonts), fonts


def test_footer_text_cannot_break_out_of_the_style_block():
    out = render.css_string('CASE-1"; } </style><script>x</script> \\ &')
    assert out.startswith('"') and out.endswith('"') and '"' not in out[1:-1]
    assert "<" not in out and ">" not in out and "&" not in out


def test_page_1_is_a_briefing_and_fits(pdfs):
    import pymupdf
    page1 = pymupdf.open(pdfs["v3"])[0].get_text()
    for part in ("RISK LEVEL", "CRITICAL", "EVIDENCE CONFIDENCE", "EXECUTIVE SUMMARY", "PRIORITY ACTIONS", "WHAT CHANGED SINCE V2",
                 "OPEN QUESTIONS", "How to read this report"):
        assert part in page1.upper() or part in page1, part


def test_pdf_renders_inside_a_running_event_loop(chromium, tmp_path):
    """Streamlit can run an asyncio loop; the renderer then prints in a worker thread (session 2)."""
    target = tmp_path / "report_v1.pdf"

    async def inside_loop():
        return render.render_pdf(F.v1(), target)

    assert asyncio.run(inside_loop()) == target and target.read_bytes()[:5] == b"%PDF-"


def test_sample_fixture_is_still_valid():
    CaseState.model_validate_json((F.SAMPLE).read_text(encoding="utf-8"))

def test_old_chromium_gets_the_fallback_footer(chromium, tmp_path):
    """Chromium < 131 ignores CSS @page margin boxes: the footer must then come from Chromium's
    own footer template, so page numbers never disappear on a teammate's older install."""
    from playwright.sync_api import sync_playwright
    html = tmp_path / "r.html"
    html.write_text(render.render_html(F.v1()), encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(html.as_uri())
        render._pdf(page, tmp_path / "old.pdf", F.v1(), css_footer=False)
        browser.close()
    import pymupdf
    text = pymupdf.open(tmp_path / "old.pdf")[0].get_text()
    assert "Page 1 of" in text and "CASE-001 · v1 · Internal" in text
    assert render._chromium_major("130.0.6723.31") < render.MARGIN_BOX_CHROMIUM <= render._chromium_major("159.0.8154.6")
