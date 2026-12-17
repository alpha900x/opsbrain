FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models/fastembed \
    TIKTOKEN_CACHE_DIR=/opt/models/tiktoken

# tesseract = OCR for scanned PDFs; tzdata = America/New_York dates in citations; libpq5 = psycopg
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tzdata libpq5 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /opt/models /app \
    && chown -R app:app /opt/models /app

WORKDIR /app

COPY pyproject.toml alembic.ini ./
COPY opsbrain ./opsbrain
RUN pip install .

COPY eval ./eval

# Pre-download the embedding model and tokenizer so the first Slack question is not slow (O-55, O-26).
# Network is needed at build time only.
RUN python -c "from opsbrain.util.tokens import count_tokens; count_tokens('warm'); \
from opsbrain.ingest.embeddings import embed_texts; r = embed_texts(['warm']); assert r.ok, r.error"

RUN chown -R app:app /opt/models /app
USER app

# No ports: Slack Socket Mode connects outbound. Migrate, then run the bot.
CMD ["sh", "-c", "alembic upgrade head && exec python -m opsbrain.cli slack-run"]
