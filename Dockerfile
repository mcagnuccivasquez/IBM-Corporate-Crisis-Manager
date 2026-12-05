# ACME Crisis Manager: container for Railway (or any Docker host). Decision D-018.
#   docker build -t acme-crisis .
#   docker run -p 8501:8501 -e ANTHROPIC_API_KEY=... -v acme-data:/data acme-crisis
# Railway sets $PORT; cases and PDFs go to /data/cases (mount a Railway volume at /data).

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# Playwright's bundled Node binary needs libatomic1, which the slim image lacks (exit 127).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && rm -rf /var/lib/apt/lists/*

# Dependencies first (cached layer), then Chromium + its system libraries for the PDF report.
COPY requirements.txt .
RUN pip install -r requirements.txt \
 && python -m playwright install --with-deps chromium

COPY . .

# Cases (state per version, chat, uploads, PDFs, cost log) live outside the image.
ENV ACME_CASES_DIR=/data/cases
EXPOSE 8501

# Listen on all interfaces and on Railway's port (the local config.toml stays localhost-only).
CMD python -m streamlit run src/app.py \
    --server.address=0.0.0.0 \
    --server.port=${PORT:-8501} \
    --server.headless=true
