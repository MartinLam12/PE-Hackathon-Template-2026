# Observability & Incident Response

Full implementation guide: [incident-response.md](incident-response.md)  
Alert playbooks: [runbooks.md](runbooks.md)

## Bronze — manual status checks

```bash
# Liveness (no database)
curl -s http://localhost:8080/health

# Prometheus metrics
curl -s http://localhost:8080/metrics | head -20

# Container state
docker compose ps
docker compose logs -f app1
```

## Structured logging

Every request logs (from `app/observability.py`):

```text
2026-07-25T03:00:00+0000 INFO app request method=GET path=/health endpoint=health status=200 duration_ms=0.42
```

## Metrics (4+ golden signals)

| Metric | Source |
|--------|--------|
| Request rate | `flask_http_request_total` |
| Error rate | 4xx/5xx ratio from `flask_http_request_total` |
| Latency p95 | `flask_http_request_duration_seconds_bucket` |
| Per-endpoint request count | `flask_http_request_duration_seconds_count{endpoint=...}` |
| CPU / memory | cAdvisor `container_*` metrics |

### Why the metrics are correct under multiple workers

Each gunicorn worker is its own process with its own registry. Left alone, a
scrape returns whichever worker answered — so with 4 workers you see roughly a
quarter of the traffic, and the number moves *down* between scrapes, which
Prometheus reads as a counter reset. `rate()` then produces nonsense.

`PROMETHEUS_MULTIPROC_DIR` (set on `app1`/`app2` in `docker-compose.yml`) puts
`prometheus_client` in multiprocess mode: workers write to shared mmap files and
a scrape aggregates across all of them. `gunicorn.conf.py` empties the directory
on boot and reaps a worker's files in `child_exit`.

Verified: 30 requests to a 4-worker instance, then six consecutive scrapes —
each returned exactly 30, monotonic.

For the same reason, Prometheus scrapes `app1:5000` and `app2:5000` directly
rather than `nginx:80`. Behind the load balancer, consecutive scrapes hit
different instances and interleave two unrelated counter series into one.

## Silver — alerting stack

```bash
# Set Discord/Slack webhook in .env
ALERT_WEBHOOK_URL=https://discord.com/api/webhooks/...

docker compose --profile monitoring up -d --build
```

| Service | Port | Role |
|---------|------|------|
| Prometheus | 9090 | Scrapes `app1:5000` + `app2:5000` + cAdvisor; evaluates alert rules |
| Alertmanager | 9093 | Routes firing alerts to webhook bridge |
| webhook-bridge | 5002 | Formats alerts for Discord/Slack |
| health-watch | — | Polls `/health` every 60 s (backup alert path) |
| cAdvisor | 8081 | Container CPU/memory metrics |

**Alert rules:** `monitoring/alert_rules.yml` — instance down (warning), full
outage (critical), 5xx rate, 4xx rate, high CPU, high memory.

**Test alerts:**

```bash
chmod +x scripts/demo_incident.sh
./scripts/demo_incident.sh
```

## Gold — Grafana dashboard

- URL: http://localhost:3000 (admin / admin)
- Dashboard: **URL Shortener — Incident Response**
- Provisioned from `monitoring/grafana/dashboards/shortener-incident.json`

## Architecture

```mermaid
flowchart LR
    Nginx --> App[Flask apps]
    App --> Logs[Logs]
    App --> Metrics["/metrics per instance"]
    Prometheus --> Metrics
    Prometheus --> cAdvisor[cAdvisor]
    Prometheus --> Alertmanager
    Alertmanager --> Bridge[webhook-bridge]
    Bridge --> Chat[Discord/Slack]
    Prometheus --> Grafana[Grafana]
    Watch[health-watch] --> Health["/health"]
    Watch --> Chat
```
