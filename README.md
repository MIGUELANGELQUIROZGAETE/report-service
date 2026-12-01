# report-service

Sistema de reportes del laboratorio CI/CD (Python 3.14, FastAPI). Consume los eventos `order.created`, enriquece cada orden con el nombre del producto del catálogo y consolida un reporte diario a partir de `order-api`.

Sigue las [convenciones de los sistemas](../../docs/guides/convenciones-sistemas.md) (sección Python). Las diferencias están en [Desviaciones](#desviaciones-de-las-convenciones).

## Componentes

Los tres salen de **una sola imagen** (`report-service/report`) y comparten el código del paquete `report_service`. El comando del contenedor elige el componente, y coincide con el `name` en `catalog-info.yaml`.

| Componente | Tipo | Comando | Qué hace |
|---|---|---|---|
| `report-api` | python-api | `report-api` (por defecto) | API REST de reportes, puerto 8000 |
| `report-worker` | python-worker | `report-worker` | Consume la cola `report.order-created`, guarda un `order_fact` por orden |
| `report-cron` | python-cron | `report-cron` | Job de una ejecución (`0 2 * * *`): consolida las órdenes de ayer en `daily_report` |

```
src/report_service/   api.py, worker.py, cron.py (entrypoints) + config, db, models, clients, logs, metrics, telemetry, health
src/report_service/migrations/   Alembic (se aplican solos al arrancar cada componente)
tests/                unitarios; tests/contract/ = Pact de los consumidores
pacts/                salida de los Pact (generada, no se versiona)
contracts/openapi.yaml, k6/smoke.js, catalog-info.yaml, Jenkinsfile, Dockerfile
```

## Endpoints (report-api)

| Método y ruta | Descripción |
|---|---|
| `GET /api/reports/daily?date=YYYY-MM-DD` | Reporte consolidado del día: `{date, orders, units, revenue, updatedAt}`. 404 si no existe, 422 si la fecha es inválida |
| `GET /api/reports/summary` | Totales de `order_fact` (órdenes, unidades, ingresos), días con reporte y top 5 de productos |
| `GET /health/live`, `GET /health/ready` | Liveness; readiness (verifica la BD, 503 si no responde) |
| `GET /metrics` | Prometheus |

El contrato está en [`contracts/openapi.yaml`](contracts/openapi.yaml); un test comprueba que coincide con las rutas reales.

El worker expone en el puerto 8000 `/health/live`, `/health/ready` (BD y conexión a RabbitMQ) y `/metrics` con los contadores `report_events_processed_total`, `report_events_failed_total` y `report_events_dead_lettered_total`.

## Comportamiento

**Worker** (mensajería según las convenciones: exchange `orders` topic, DLX `orders.dlx` fanout, cola `report.order-created`, DLQ `report.order-created.dlq`):
- Es idempotente por `eventId`: si ya está en `processed_event`, confirma el mensaje sin hacer nada.
- Llama a `GET {CATALOG_API_URL}/api/products/{id}` (timeout de 3 s) y guarda `order_fact` y `processed_event` en una misma transacción.
- Cualquier fallo (catálogo caído, 404, mensaje inválido, BD) se reintenta hasta 3 veces con espera creciente (1 s, 2 s). Al tercer fallo hace `nack` sin requeue y el mensaje va a la DLQ.

**Cron**:
- Pide `GET {ORDER_API_URL}/api/orders?since=<ayer>T00:00:00`, se queda con las órdenes creadas ayer y hace upsert en `daily_report` (órdenes, unidades, ingresos). `order-api` es la fuente de verdad.
- Concilia con `order_fact`: si hay órdenes que `order-api` tiene y los eventos no trajeron, escribe el log `reconciliation_mismatch` con los ids (no falla el job).
- Al terminar escribe el log `daily_report_ok` con la fecha y el momento de actualización. Como un job de una ejecución no se puede scrapear, la métrica `report_daily_last_update_timestamp_seconds` la expone `report-api` leyendo `daily_report.updated_at` (sirve para alertar si el reporte se atrasa).
- Código de salida: `0` si guardó el reporte, `1` si falló.
- Las fechas de `order-api` no traen zona horaria: "ayer" se calcula con la fecha del contenedor (UTC).

## Variables de entorno

Todas son opcionales; los valores por defecto sirven para local.

| Variable | Por defecto | Uso |
|---|---|---|
| `DB_URL` | `postgresql://report:report@localhost:5432/report` | También acepta `jdbc:postgresql://...` y `sqlite:///ruta` (solo para pruebas) |
| `DB_USERNAME`, `DB_PASSWORD` | (los de `DB_URL`) | Si existen, sustituyen usuario y contraseña de la URL |
| `RABBITMQ_HOST`, `RABBITMQ_PORT` | `localhost`, `5672` | Worker |
| `RABBITMQ_USERNAME`, `RABBITMQ_PASSWORD` | `guest`, `guest` | Worker |
| `CATALOG_API_URL` | `http://localhost:8080` | Worker |
| `ORDER_API_URL` | `http://localhost:8081` | Cron |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | (vacío = trazas apagadas) | OTLP/HTTP, p. ej. `http://localhost:4318` |
| `OTEL_SERVICE_NAME` | el nombre del componente | |
| `PORT` | `8000` | Puerto HTTP de api y worker |
| `HTTP_TIMEOUT_SECONDS`, `RETRY_BACKOFF_SECONDS` | `3`, `1` | Timeout hacia otras APIs; espera base entre reintentos |

Los logs salen en JSON por stdout (structlog) e incluyen siempre `trace_id`: el de OpenTelemetry si está activo, el del header `traceparent` o uno nuevo por petición/mensaje.

## Correr en local

Requisitos: [uv](https://docs.astral.sh/uv/) y Docker.

```powershell
uv sync                               # crea .venv con Python 3.14
uv run ruff check .
uv run pytest --cov                   # unitarios + Pact (genera pacts/*.json)

# dependencias locales
docker run -d --name pg -p 5432:5432 -e POSTGRES_USER=report -e POSTGRES_PASSWORD=report -e POSTGRES_DB=report postgres:17-alpine
docker run -d --name mq -p 5672:5672 rabbitmq:4-alpine

uv run report-api                     # http://localhost:8000/api/reports/summary
uv run report-worker                  # necesita catalog-api en CATALOG_API_URL
uv run report-cron                    # necesita order-api en ORDER_API_URL

k6 run -e BASE_URL=http://localhost:8000 k6/smoke.js
```

Imagen (el entrypoint se elige con el comando):
```powershell
docker build -t report-service/report:dev .
docker run --rm -p 8000:8000 report-service/report:dev                # report-api
docker run --rm report-service/report:dev report-worker
docker run --rm report-service/report:dev report-cron
```
El Dockerfile usa `ghcr.io/astral-sh/uv:python3.14-bookworm-slim` para construir (`uv sync --locked --no-dev`, `UV_COMPILE_BYTECODE=1`) y `python:3.14-slim` como runtime, con usuario no-root (uid 10001).

## Tests

- **Unitarios** (`tests/`): idempotencia, decisión y flujo de DLQ, topología AMQP, matemática del reporte (con `Decimal`), upsert, conciliación, endpoints con `TestClient`, migraciones (el esquema de Alembic coincide con los modelos), logs y salud. Usan SQLite en memoria; en producción es PostgreSQL.
- **Pact** (`tests/contract/`, pact-python 4.x con la API v3+, especificación V4):

  | Consumidor | Proveedor | Interacciones | Archivo |
  |---|---|---|---|
  | `report-worker` | `catalog-api` | `GET /api/products/{id}` (existe, 404) | `pacts/report-worker-catalog-api.json` |
  | `report-cron` | `order-api` | `GET /api/orders?since=...` (con órdenes, vacío) | `pacts/report-cron-order-api.json` |

  Cada pact solo especifica los campos que el consumidor usa. La verificación del proveedor y el broker se integran en las fases 6 y 7. Los `pacts/*.json` se generan en cada corrida y no se versionan; el pipeline los publica.

  `pact-python` 4.2.0 publica `pact-python-ffi` como wheel `abi3` para Windows, Linux y macOS, así que funciona con Python 3.14 sin compilar nada. Si se instalara en una plataforma sin esa wheel, los tests de `tests/contract/` se omiten solos (`pytest.importorskip`) con el motivo en el reporte.

## Desviaciones de las convenciones

- **Un paquete y una imagen en la raíz**, en vez de una carpeta por componente: api, worker y cron comparten modelos, clientes, logs y migraciones, y duplicarlos en tres imágenes no aporta nada. En `catalog-info.yaml` los tres componentes tienen `path: .` y el comando de arranque es el `name` del componente.
- **`report-cron` no levanta servidor HTTP** (`port: null`): es un job de una ejecución, y un servidor de salud y métricas no tendría quién lo consulte. Su resultado queda en el código de salida, el log `daily_report_ok` y `daily_report.updated_at`.
- **`subscribes`** en `catalog-info.yaml` (worker) no está en el esquema de las convenciones; se agregó para declarar el evento que consume, simétrico a `publishes`.
- **Los reintentos son en proceso**, no por `x-delivery-count`: la cola es clásica y solo lleva `x-dead-letter-exchange`, como piden las convenciones. Por eso un mensaje inválido también gasta sus 3 intentos antes de ir a la DLQ.
- **`DB_URL` acepta el estilo JDBC** (`jdbc:postgresql://host:5432/db`) para poder reutilizar el valor que ya se entrega a los sistemas Spring.
- **`contracts/openapi.yaml` está escrito a mano** (OpenAPI 3.0.3) y solo describe `/api/*`; salud y métricas no forman parte del contrato.
