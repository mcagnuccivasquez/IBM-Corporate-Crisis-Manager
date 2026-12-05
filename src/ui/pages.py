"""The website pages around the Crisis Manager: Home, How to use, Workflow, Team.

Each page is a full-bleed HTML page (src/ui/assets/*.html) rendered by theme.render_page.
The Crisis Manager itself (the chat) is src/ui/crisis_manager.py.
"""

from __future__ import annotations

from html import escape

from src.ui import theme

# Team: fill in each LinkedIn URL when available (None shows "coming soon").
TEAM = [
    {"name": "Matteo", "role": "Project lead · Director", "agents": ["A0 Case Orchestrator", "Foundations & app"],
     "about": "Architecture, shared contract, Claude wrapper, the orchestration pipeline and this app.", "linkedin": None},
    {"name": "Giacomo", "role": "Evidence", "agents": ["A1 Evidence Analyst"],
     "about": "Reads every upload, registers sources and rates each claim, from confirmed to misleading.", "linkedin": None},
    {"name": "Junda", "role": "Impact & risk", "agents": ["A2 Impact Assessors", "Risk engine"],
     "about": "Severity × Likelihood in three domains and the code that turns scores into the risk level.", "linkedin": None},
    {"name": "Serdar", "role": "Actions & reporting", "agents": ["A3 Action Planner", "A5 Report Writer"],
     "about": "The action register with owners and approvals, and the versioned PDF report.", "linkedin": None},
    {"name": "Alibek", "role": "Quality", "agents": ["A4 Critic & Outlook", "Test scenarios S1–S3"],
     "about": "The critic that checks every report against known traps, and the scenarios we test against.", "linkedin": None},
]

LINKEDIN_ICON = ('<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M20.45 20.45h-3.56'
                 'v-5.57c0-1.33-.03-3.04-1.85-3.04-1.85 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 '
                 '3.6 0 4.27 2.37 4.27 5.46v6.28zM5.34 7.43a2.06 2.06 0 1 1 0-4.13 2.06 2.06 0 0 1 0 4.13zM7.12 20.45H3.56V9h3.56v11.45z'
                 'M22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0z"/></svg>')

TEAM_CSS = """
<style>
.tm-hero{position:relative;overflow:hidden;padding:110px 0 50px}
.tm-hero .acme-flow{opacity:.25}.tm-hero .acme-wrap{position:relative;z-index:1}
.tm-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:20px}
.tm-card{display:flex;flex-direction:column;min-height:330px}
.tm-av{width:76px;height:76px;border-radius:50%;padding:2px;background:conic-gradient(from 200deg,#2f6fb5,#8b7cdc,#e07aa5,#2f6fb5);
  margin-bottom:22px;transition:transform .6s cubic-bezier(.2,.8,.2,1)}
.tm-card:hover .tm-av{transform:rotate(-8deg) scale(1.06)}
.tm-av span{width:100%;height:100%;border-radius:50%;display:grid;place-items:center;background:#fff;color:var(--ink);font-size:26px;font-weight:500;letter-spacing:-.02em}
.tm-card h3{font-size:24px;font-weight:600;margin:0;letter-spacing:-.02em}
.tm-role{font-family:"IBM Plex Mono",monospace;font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--sky);margin:6px 0 14px}
.tm-card p{color:var(--ink-soft);font-size:14px;margin:0 0 16px}
.tm-agents{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:22px}
.tm-li{margin-top:auto;align-self:flex-start;padding:10px 18px;font-size:14px}
.tm-li.off{opacity:.55;cursor:default;pointer-events:none}
</style>
"""


def _member_card(m: dict, i: int) -> str:
    initials = escape(m["name"][:1])
    chips = "".join(f'<span class="acme-chip">{escape(a)}</span>' for a in m["agents"])
    if m.get("linkedin"):
        link = (f'<a class="acme-btn tm-li" href="{escape(m["linkedin"])}" target="_blank" rel="noopener noreferrer">'
                f'{LINKEDIN_ICON} LinkedIn <span class="arrow">↗</span></a>')
    else:
        link = f'<span class="acme-btn tm-li off">{LINKEDIN_ICON} LinkedIn · coming soon</span>'
    delay = f" d{i % 4}" if i % 4 else ""
    return (f'<div class="acme-card tm-card reveal{delay}"><div class="tm-av"><span>{initials}</span></div>'
            f'<h3>{escape(m["name"])}</h3><div class="tm-role">{escape(m["role"])}</div>'
            f'<p>{escape(m["about"])}</p><div class="tm-agents">{chips}</div>{link}</div>')


def home() -> None:
    theme.render_page(theme.fill(theme.asset("home.html"), LOGO=theme.logo_data_uri()), orb=True)


def how_to() -> None:
    theme.render_page(theme.asset("how_to.html"))


def workflow() -> None:
    theme.render_page(theme.asset("workflow.html"))


def team() -> None:
    cards = "".join(_member_card(m, i) for i, m in enumerate(TEAM))
    theme.render_page(
        TEAM_CSS
        + '<section class="tm-hero"><div class="acme-flow"></div><div class="acme-wrap">'
        + '<div class="acme-eyebrow reveal">The team</div>'
        + '<h1 class="acme-h1 reveal d1">Five people.<br><span class="acme-grad-text">Six agents.</span></h1>'
        + '<p class="acme-lead reveal d2">Each of us owns one part of the system, from the evidence it reads to the report it writes. '
          "Everything is reviewed through pull requests before it reaches the app.</p></div></section>"
        + f'<section class="acme-section" style="padding-top:20px"><div class="acme-wrap tm-grid">{cards}</div></section>'
    )
