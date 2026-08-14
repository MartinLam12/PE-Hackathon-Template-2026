# Incident response runbooks

Step-by-step guides for alerts defined in [`monitoring/alert_rules.yml`](../monitoring/alert_rules.yml). Use with the Grafana dashboard **URL Shortener — Incident Response** and structured logs from `docker compose logs`.

---

## ShortenerInstanceDown (warning)

**Trigger:** Prometheus cannot scrape one app instance for 1 minute. The alert
label `instance` names which one.

**What it means:** A single instance is unreachable. Nginx ejects it after 2
failed attempts and keeps serving from the survivor, so **users may see nothing
at all** — capacity is halved but the service is up. Treat it as urgent-but-not-
paging, and fix it before the second instance follows.

**Confirm that before believing it.** This alert fires on Prometheus failing to
scrape an instance, which says nothing about whether Nginx can still reach the
*other* one. If the app containers were recreated while Nginx kept running, it
can be holding addresses that no longer belong to either instance, and losing
one instance is then a full outage rather than a degradation — the failure in
[failure-modes.md](failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process).
Step 1 below distinguishes the two in a couple of seconds; do it first.

### Diagnose

1. **Check users are actually being served**, and by whom:
   ```bash
   for i in $(seq 1 10); do
     curl -s -o /dev/null -w "%{http_code} " localhost:8080/health
   done; echo
   curl -s -o /dev/null -D - localhost:8080/health | grep -i x-upstream-addr
   ```
   All `200` and a surviving instance's address: this is the degradation the
   alert describes, carry on below. Any `502`: it is not — jump to
   **[ShortenerDown](#shortenerdown-critical)** and check
   `docker compose logs nginx` for `no live upstreams`, which means Nginx is
   dialling addresses that are no longer the app tier's.
2. Grafana **Scrape health** panel — one series at `0`, the other at `1`.
3. `docker compose ps` — find the unhealthy container.
4. `docker compose logs --tail=100 app1` (or `app2`) — look for the crash.
5. Confirm the survivor is carrying the load: request rate should be unchanged,
   p95 higher.

### Remediate

1. Restart the dead instance: `docker compose restart app1`
2. Confirm its scrape health returns to `1` within ~30 s.
3. If it dies again immediately, check Postgres connection limits — 2 instances
   x 4 workers x 8 pooled connections is 64 worst case (see `docker-compose.yml`).

---

## ShortenerDown (critical)

**Trigger:** No app instance has been scrapable for 1 minute — a full outage.

**What it means:** Every instance is unreachable or not exporting metrics. Users
are getting errors right now.

### Diagnose

1. Check Grafana **Scrape health** stat panel — all series should be `0`.
2. Run manual checks:
   ```bash
   curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8080/health
   curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8080/metrics
   docker compose ps
   ```
3. Inspect logs:
   ```bash
   docker compose logs --tail=100 nginx app1 app2
   ```
4. If `app1`/`app2` are up and healthy but Nginx logs `no live upstreams` or
   `connect() failed`, compare the addresses Nginx is dialling against the ones
   the containers actually have:
   ```bash
   docker compose logs nginx | grep -o 'http://172[0-9.]*:5000' | sort -u
   docker network inspect "$(docker compose ps -q app1 \
     | xargs docker inspect --format '{{range $n,$_ := .NetworkSettings.Networks}}{{$n}}{{end}}')" \
     --format '{{range .Containers}}{{.Name}} {{.IPv4Address}}{{"\n"}}{{end}}'
   ```
   A mismatch is
   [stale upstream resolution](failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process).
   `docker compose restart nginx` clears it immediately; the watcher should
   have done it within ~5s, so if it did not, check that
   `40-upstream-reload.sh` is still running inside the container
   (`docker compose exec nginx ps -eo args | grep upstream-reload`).

### Remediate

1. Restart failed containers: `docker compose restart app1 app2 nginx`
2. If Postgres is down, see [Database unavailable](failure-modes.md#database-unavailable).
3. Confirm recovery: scrape health returns `1`, `/health` returns 200.

---

## HighErrorRate (warning)

**Trigger:** More than 5% of HTTP requests return 5xx for 2 minutes.

**What it means:** Application or database errors are affecting users.

### Diagnose

1. Open Grafana → **Error rate (5xx)** panel — note when the spike started.
2. Check **Response latency p95** — often rises with DB issues.
3. Search logs for 503/500:
   ```bash
   docker compose logs app1 app2 | rg "status=50"
   ```
4. Hit a failing route directly:
   ```bash
   curl -s http://localhost:8080/urls | head
   ```

### Remediate

1. If logs show `Database unavailable`, restart Postgres: `docker compose restart postgres`
2. If one app instance is bad, restart it: `docker compose restart app1`
3. Verify error rate drops in Grafana within 2–3 minutes.

---

## HighClientErrorRate (warning)

**Trigger:** More than 20% of requests return 4xx for 2 minutes.

**What it means:** Clients sending bad input or requesting missing short codes — usually not a server outage.

### Diagnose

1. Grafana **Request rate** — is traffic abnormal?
2. Sample a 404/400 from logs:
   ```bash
   docker compose logs app1 | rg "status=40"
   ```
3. Confirm API behaviour matches [failure-modes.md](failure-modes.md).

### Remediate

1. Usually no restart needed — document bad client or bad short codes.
2. If unexpected, check recent deploys and roll back if needed.

---

## HighAppCPU (warning)

**Trigger:** An `app1` or `app2` container exceeds ~75% of one CPU core for 2 minutes.

**What it means:** Load is high or a hot loop is burning CPU.

### Diagnose

1. Grafana **App CPU (containers)** — which instance?
2. Compare **Request rate** — organic load vs. runaway traffic.
3. Run load test history: see [performance.md](performance.md).

### Remediate

1. Scale horizontally: ensure both `app1` and `app2` are up behind nginx.
2. Enable/verify Redis cache (`REDIS_URL` set, `CACHE_DISABLED` unset).
3. If attack traffic, rate-limit at nginx or block source IPs.

---

## HighAppMemory (warning)

**Trigger:** App container RSS above ~400 MB for 2 minutes.

**What it means:** Memory pressure — possible leak or traffic spike.

### Diagnose

1. Grafana **App memory (containers)** panel.
2. `docker stats app1 app2` for live usage.
3. Check for large list queries without pagination limits.

### Remediate

1. Restart the affected container: `docker compose restart app1`
2. Review `GET /urls` pagination defaults in `app/routes/urls.py`.
3. Monitor memory after restart in Grafana.

---

## Health watch alerts (backup path)

If Prometheus is down, [`scripts/health_watch.py`](../scripts/health_watch.py) polls `/health` every 60 seconds and posts to `ALERT_WEBHOOK_URL` when unhealthy.

```bash
export ALERT_WEBHOOK_URL="https://discord.com/api/webhooks/..."
uv run python scripts/health_watch.py --url http://localhost:8080/health
```

Follow the same diagnose/remediate steps as **ShortenerDown**.

---

## Escalation

1. Check runbook for the firing alert (this file).
2. Use Grafana dashboard + logs to confirm root cause.
3. Apply remediate steps; wait one evaluation interval (2 min for most rules).
4. If still firing after 15 minutes, page the team lead and attach Grafana screenshot + `docker compose ps` output.
