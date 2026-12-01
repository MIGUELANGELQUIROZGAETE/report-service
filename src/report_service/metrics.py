"""Métricas Prometheus compartidas (registro global de prometheus_client)."""

from prometheus_client import Counter, Gauge, Histogram

EVENTS_PROCESSED = Counter("report_events_processed", "Eventos order.created procesados")
EVENTS_FAILED = Counter("report_events_failed", "Intentos fallidos de procesar un evento")
EVENTS_DEAD_LETTERED = Counter(
    "report_events_dead_lettered", "Eventos rechazados a la DLQ tras agotar los intentos"
)

HTTP_REQUESTS = Counter(
    "report_http_requests", "Peticiones HTTP de report-api", ["method", "path", "status"]
)
HTTP_DURATION = Histogram(
    "report_http_request_duration_seconds", "Duración de las peticiones", ["method", "path"]
)

DAILY_REPORT_LAST_UPDATE = Gauge(
    "report_daily_last_update_timestamp_seconds",
    "Momento en que report-cron actualizó por última vez un reporte diario (0 = nunca)",
)
