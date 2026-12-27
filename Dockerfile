FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AIRLOK_HOST=0.0.0.0 \
    AIRLOK_PORT=8080 \
    AIRLOK_POLICY_FILE=/app/config/enterprise.toml \
    AIRLOK_STATE_DIR=/var/lib/airlok

WORKDIR /app

COPY pyproject.toml LICENSE NOTICE README.md ./
COPY src ./src
COPY demos ./demos
COPY config ./config

RUN python -m pip install --no-cache-dir -e ".[http,iam]" \
    && mkdir -p /var/lib/airlok

RUN useradd --create-home --uid 10001 airlok \
    && chown -R airlok:airlok /var/lib/airlok

USER 10001:10001

EXPOSE 8080

CMD ["python", "-m", "demos.http_gateway"]
