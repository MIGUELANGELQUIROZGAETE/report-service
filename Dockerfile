# Una sola imagen para report-api, report-worker y report-cron: el comando elige el entrypoint.
#   docker run report-service/report:dev                 -> report-api (por defecto)
#   docker run report-service/report:dev report-worker   -> worker
#   docker run report-service/report:dev report-cron     -> job de una ejecución

# --- build: uv instala solo dependencias de producción y el paquete como wheel
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# Primero las dependencias: esta capa solo se reconstruye si cambia uv.lock
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# --- runtime: sin uv, sin compiladores, sin root
FROM python:3.14-slim
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=build --chown=10001:10001 /app/.venv /app/.venv
USER 10001:10001
EXPOSE 8000
CMD ["report-api"]
