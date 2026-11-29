FROM python:3.11-slim

RUN set -eux; \
    apt-get update && apt-get install -y \
        curl \
        git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# pip-Downloads ueber einen BuildKit-Cache-Mount wiederverwenden. Der Mount
# landet NICHT im Image (klein bleibt es), beschleunigt aber Rebuilds auf dem
# Runner deutlich — der Build lief dort zuletzt in den 900s-Timeout.
# (DOCKER_BUILDKIT=1 setzt die Workflow-Datei.)
# Layer 1: Install dependencies (cached until pyproject.toml or poetry.lock changes)
COPY pyproject.toml poetry.lock /app/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip \
    && mkdir -p /app/src/homelab && touch /app/src/homelab/__init__.py \
    && pip install /app \
    # Analyse-Bibliotheken fuer die Pipelines mit in das Image backen (gepinnt,
    # um Versions-Drift zu vermeiden). scipy ist Abhaengigkeit von scikit-learn,
    # wird aber explizit mitinstalliert.
    && pip install "scipy==1.17.1" "scikit-learn==1.9.1" \
    && rm -rf /app/src \
    && pip uninstall -y homelab

# Layer 2: Install application code (invalidated when src/ changes)
COPY src /app/src
RUN --mount=type=cache,target=/root/.cache/pip pip install /app

RUN git --version && python3 --version

CMD ["python3"]
