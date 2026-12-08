# ACME Crisis Manager in IBM watsonx Orchestrate

The six-agent pipeline (A0–A5) runs on our server and is connected to watsonx Orchestrate as an
**external agent** (`provider: external_chat`). Orchestrate sends the chat to
`POST /chat/completions` (`src/api.py`); the answer streams back as server-sent events. Each agent
step (A0 intent, A1 evidence, A2 impacts, risk engine, A3 actions, A4 critic, A5 report) appears
in Orchestrate's chain of thought, and the final message carries the case ID, the summary and a
signed link to the report PDF. One Orchestrate thread = one case (`X-IBM-THREAD-ID`).

Protocol reference: IBM's `watsonx-orchestrate-developer-toolkit/external_agent/spec.yaml`.

## 1. Deploy the endpoint (Railway, second service)

The web app stays as it is. The endpoint is a **second service from the same GitHub repo**:

1. Railway project → **New** → **GitHub Repo** → this repo.
2. New service → **Variables**:
   - `ACME_SERVICE` = `api` (the Dockerfile then starts `src/api.py` instead of the web app)
   - `ANTHROPIC_API_KEY` = the team key
   - `ORCHESTRATE_API_KEY` = a long random secret, e.g. from
     `python -c "import secrets; print(secrets.token_urlsafe(32))"`
3. **Volume** mounted at `/data` (cases and PDFs; same as the web service).
4. **Settings → Networking → Generate Domain**, e.g. `https://acme-api-production.up.railway.app`.
5. Check: `https://<domain>/health` → `ok`.

Every call without `Authorization: Bearer <ORCHESTRATE_API_KEY>` (or `X-API-Key`) is refused,
because each turn spends API money.

## 2. Register the agent in Orchestrate (ADK)

```bash
orchestrate env activate crisis            # your Orchestrate instance
# in a local copy of acme_crisis_manager.yaml: set api_url = https://<domain>/chat/completions
#                                              and token   = <ORCHESTRATE_API_KEY>  (never commit it)
orchestrate agents import -f orchestrate/acme_crisis_manager.yaml
orchestrate agents import -f orchestrate/acme_crisis_desk.yaml   # optional native front desk
```

No CLI? In the Orchestrate agent editor: **Toolset → Add agent → Import from external sources →
External agent**, protocol *external chat*, with the same URL, Bearer token, streaming on.

## 3. Try it

In the Orchestrate chat, pick **ACME Crisis Manager** (or *acme_crisis_desk*) and send the S3
message (`tests/scenarios/S3/turn_1.md`). Expect the agent steps in the reasoning panel, then the
summary and the PDF link after about 2–3 minutes. Later messages in the same thread continue the
same case (v2, v3 …).

## Local test (free, stub agents)

```bash
ACME_API_STUBS=1 ORCHESTRATE_API_KEY=localtest uvicorn src.api:app --port 8010
curl -N -X POST http://127.0.0.1:8010/chat/completions -H "Authorization: Bearer localtest" \
  -H "Content-Type: application/json" -d '{"model":"acme","stream":true,"messages":[{"role":"user","content":"test"}]}'
```

## Limits

- Text only: attachments sent in Orchestrate are not forwarded (use the web app for screenshots/PDFs).
- A real turn takes 2–5 minutes; the stream sends a progress step at least every 20 s. If
  Orchestrate closes the connection, the run is stopped and nothing is saved.
- The system drafts and recommends only (R18); the endpoint sends nothing anywhere.
