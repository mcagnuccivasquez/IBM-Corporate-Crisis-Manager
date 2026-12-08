"""Shared look for every page: global CSS, the intro overlay, the logo, and a helper to
render custom HTML pages (with JavaScript) inside Streamlit.

Static files live in src/ui/assets/. The logo source is assets/logos/ (repo root); a small
web copy is generated once in src/ui/assets/logo_web.png so pages stay light.
"""

from __future__ import annotations

import base64
import re
import time
from functools import lru_cache
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent / "assets"
LOGO_SOURCE = ROOT / "assets" / "logos" / "Futuristic Sakura U Monogram.png"
LOGO_WEB = ASSETS / "logo_web.png"
PRODUCT_NAME = "ACME Crisis Manager"


def logo_path() -> Path:
    """Small PNG copy of the team logo (256 px), created from the original if missing."""
    if not LOGO_WEB.exists() and LOGO_SOURCE.exists():
        from PIL import Image

        img = Image.open(LOGO_SOURCE).convert("RGBA")
        bbox = img.getbbox()  # trim the transparent margin
        if bbox:
            img = img.crop(bbox)
        img.thumbnail((256, 256))
        img.save(LOGO_WEB, optimize=True)
    return LOGO_WEB


@lru_cache(maxsize=None)
def logo_data_uri() -> str:
    path = logo_path()
    if not path.exists():
        return ""
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


@lru_cache(maxsize=None)
def asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def fill(template: str, **values: str) -> str:
    """Replace {{KEY}} placeholders (simple, no escaping: values are our own HTML/text)."""
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


_SCRIPT = re.compile(r"<script>(.*?)</script>", re.DOTALL | re.IGNORECASE)
# Decodes base64 (UTF-8) and runs it; written without any "<" on purpose (see _armor_scripts).
_LOADER = ('(()=>{{const s=atob("{b64}");const b=new Uint8Array(s.length);'
           'for(let i=0;i!==s.length;i++)b[i]=s.charCodeAt(i);(0,eval)(new TextDecoder().decode(b));}})();')


def _armor_scripts(html: str) -> str:
    """Streamlit sanitises st.html with DOMPurify, which deletes any <script> whose text
    contains "<" followed by a letter or "/" (e.g. `i<5` in a shader, or an HTML string).
    So every inline script is passed base64-encoded and decoded in the browser."""
    def armor(m: re.Match) -> str:
        b64 = base64.b64encode(m.group(1).encode("utf-8")).decode("ascii")
        return "<script>" + _LOADER.format(b64=b64) + "</script>"
    return _SCRIPT.sub(armor, html)


_SVG = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)
# Puts each armoured SVG back in place (DOMPurify's HTML profile removes <svg> entirely).
_SVG_RESTORE = ('document.querySelectorAll("[data-svg]").forEach((el)=>{const s=atob(el.dataset.svg);'
                'const b=new Uint8Array(s.length);for(let i=0;i!==s.length;i++)b[i]=s.charCodeAt(i);'
                'el.outerHTML=new TextDecoder().decode(b);});')


def _armor_svgs(html: str) -> str:
    """Replace every <svg> by a placeholder carrying it base64-encoded, plus a script that
    restores them in the browser."""
    found = False

    def armor(m: re.Match) -> str:
        nonlocal found
        found = True
        return f'<span data-svg="{base64.b64encode(m.group(0).encode("utf-8")).decode("ascii")}"></span>'
    html = _SVG.sub(armor, html)
    return html + f"<script>{_SVG_RESTORE}</script>" if found else html


def show_html(html: str) -> None:
    """st.html with JavaScript enabled; scripts and SVGs protected from the sanitiser."""
    st.html(_armor_scripts(_armor_svgs(html)), unsafe_allow_javascript=True)


def eyebrow(text: str) -> None:
    """Small gradient-dash label above a page title (.acme-eyebrow in site.css)."""
    st.html(f'<div class="acme-eyebrow" style="margin-top:8px">{text}</div>')


def apply_global() -> None:
    """Global CSS, the sakura background and the one-time intro overlay. Call once per run."""
    st.html(f"<style>{asset('site.css')}</style>")
    show_html(asset("sakura.html"))
    show_html(fill(asset("intro.html"), LOGO=logo_data_uri(), WORDMARK=PRODUCT_NAME))
    show_html(fill(asset("loader.html"), LOGO=logo_data_uri()))


def page_ready() -> None:
    """Hide the page-change loading screen (loader.html). Called once the page's main content
    is drawn: at the end of every run (app.py) and before the Crisis Manager waits on a run."""
    show_html(f'<span class="acme-ready" data-t="{time.time_ns()}" hidden></span>'
              "<script>window.acmeLoader && window.acmeLoader.done();</script>")


def render_page(body_html: str, *, orb: bool = False) -> None:
    """Render a full-bleed custom page with the shared effects (and the orb script if used)."""
    scripts = asset("fx.js") + ("\n" + asset("orb.js") if orb else "")
    show_html(f'<div class="acme acme-fullbleed">{body_html}</div><script>{scripts}</script>')
