// Smoke test de report-api. Uso: k6 run -e BASE_URL=http://localhost:8000 k6/smoke.js
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';

export const options = {
  vus: 5,
  duration: '30s',
  thresholds: {
    http_req_duration: ['p(95)<500'],
    http_req_failed: ['rate<0.01'],
  },
};

// 404 es válido en /daily: significa "todavía no hay reporte de ese día".
http.setResponseCallback(http.expectedStatuses(200, 404));

function yesterday() {
  return new Date(Date.now() - 24 * 3600 * 1000).toISOString().slice(0, 10);
}

export default function () {
  const live = http.get(`${BASE_URL}/health/live`);
  check(live, { 'live 200': (r) => r.status === 200 });

  const ready = http.get(`${BASE_URL}/health/ready`);
  check(ready, { 'ready 200': (r) => r.status === 200 });

  const summary = http.get(`${BASE_URL}/api/reports/summary`);
  check(summary, {
    'summary 200': (r) => r.status === 200,
    'summary tiene totales': (r) => r.json('orders') !== undefined,
  });

  const daily = http.get(`${BASE_URL}/api/reports/daily?date=${yesterday()}`);
  check(daily, { 'daily 200 o 404': (r) => r.status === 200 || r.status === 404 });

  sleep(1);
}
