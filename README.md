# ACME Corporate Crisis Manager

Multi-agent system that assesses an emerging corporate crisis from company documents and new evidence, and produces a versioned Crisis Management Report (one PDF per version). IBM Use Case 2, group project.

**Start here:** [AGENTS.md](AGENTS.md) (how to work) · [STATUS.md](STATUS.md) (what's happening now) · [PROJECT.md](PROJECT.md) (architecture and decisions) · [agents/](agents/) (one spec per agent)

## Quick start
Requires **Python 3.11 or newer** (macOS ships 3.9: use e.g. `uv venv --python 3.12` or python.org; Windows: `py -3.13 -m venv .venv`).
```bash
python -m venv .venv          # then activate it
pip install -r requirements.txt
python -m playwright install chromium     # PDF engine, once
cp .env.example .env          # add your key: ANTHROPIC_API_KEY=sk-ant-...  (no spaces, no quotes)
pytest                        # no API key needed
python -m src.pipeline --stubs --text "Customers report hot PCX-100 chargers"   # full flow on stubs
streamlit run src/app.py      # web app: Home · Crisis Manager (chat) · How to use · Workflow · Team
```

## Deploy (Railway)
The repo builds as a Docker image (`Dockerfile`, `railway.json`; decision D-018). In Railway:
1. **New project → Deploy from GitHub repo** → this repo. Railway builds the `Dockerfile` automatically (first build ≈ 5 min: it installs Chromium for the PDF report).
2. **Variables:** `ANTHROPIC_API_KEY` (required). Optional: `ACME_MODEL`, `ACME_MODEL_LIGHT`, `ACME_STUB_AGENTS`. Don't set `PORT`: Railway does.
3. **Volume:** add one and mount it at **`/data`**. Cases, uploads and PDFs are kept in `/data/cases`; without a volume they are lost on every redeploy.
4. **Settings → Networking → Generate Domain** to get the public URL.

The deployed app has **no login**: anyone with the URL can start report turns on your API key (≈ $1 each). Set a monthly **spend limit** on that key in the Anthropic Console, and share the URL only with the team.
