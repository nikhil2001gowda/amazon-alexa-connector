FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ECHO_HOME_CONTROL_STATE=/data
WORKDIR /app
COPY requirements.txt pyproject.toml README.md ./
COPY src ./src
COPY vendor ./vendor
RUN pip install --no-cache-dir -r requirements.txt \
 && pip install --no-cache-dir --no-deps . \
 && useradd --create-home --uid 10001 echoctl \
 && mkdir -p /data && chown echoctl:echoctl /data
USER echoctl
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=4)" || exit 1
# Bind all interfaces INSIDE container only; compose publishes
# 127.0.0.1 on host. Bearer token still required for every endpoint.
CMD ["echoctl", "serve", "--host", "0.0.0.0", "--port", "8765", "--allow-lan"]
