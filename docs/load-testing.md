# Load testing

Load tests are written with [Locust](https://locust.io/) in [loadtest/locustfile.py](../loadtest/locustfile.py). Raw results — CSVs and Locust's HTML reports — are committed under [loadtest/results/](../loadtest/results/).

Three workloads live in the locustfile:

| Class | Think time | Purpose |
|---|---|---|
| `ShortenerUser` | 0.1–1 s | The original mixed workload. Unchanged since Bronze so the tier-over-tier numbers compare like with like. |
| `RealisticUser` | 0.1–1 s | Read-heavy (90% redirects on existing codes), which is how a URL shortener is actually used. Used for the cache A/B. |
| `SaturationUser` | none | `RealisticUser` with think time removed, to find the actual ceiling. |

For the Gold bottleneck analysis and the cache A/B, see [performance.md](performance.md).

## About these numbers

Every figure on this page was re-measured on **2026-08-13**, after the load
balancer bug in
[failure-modes.md](failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process)
was found and fixed. The files in [results/](../loadtest/results/) are those
re-runs; the earlier ones are in git history.

Two things are worth knowing before reading the tables.

**The earlier runs were not corrupted by the bug.** That was the first thing
checked, because a load balancer serving 502s would invalidate everything
here. It did not: every committed run recorded **0 failures**, with empty
`*_failures.csv` files, and Locust counts a 502 as a failure. Traffic reached
the app instances. The bug only bites once a container has been recreated
underneath a running nginx, and none of those runs were taken in that state.
The reason to re-measure was the fix itself, not the bug — see
[performance.md](performance.md#what-upstream-keepalive-is-worth).

**Bronze and Silver measure builds that no longer exist.** They were taken
before pagination, caching and connection pooling landed, so their original
numbers cannot be reproduced by anything in this repo today and are not
directly comparable to Gold. What the re-runs below measure is the *current*
build at 50 and 200 users. Where that changes the story, the original figure
is given alongside.

## Bronze — baseline (single instance)

Single Flask instance (`app1`), run directly via gunicorn, no load balancer.

```bash
docker compose up -d postgres app1
uv run locust -f loadtest/locustfile.py --host http://localhost:5001 \
  --headless -u 50 -r 10 --run-time 45s
```

**Result:** 50 concurrent users, 4458 requests, **0 failures (0% error rate)**.

| Metric | Value | Originally recorded |
|---|---|---|
| Median response time | 5 ms | 6 ms |
| p95 response time | 11 ms | 14 ms |
| p99 response time | 20 ms | 24 ms |
| Max response time | 72 ms | 36 ms |
| Throughput | ~101 req/s | ~101 req/s |

Throughput is identical because it was never a property of the service: 50
users with 0.1–1 s think time can only issue about 101 req/s no matter how
fast the backend is. This run does not pass through Nginx at all — it hits
`app1` directly on port 5001 — so it is the one tier the load balancer bug
could not have touched under any circumstances.

## Silver — scaled (2 instances + load balancer)

Two Flask instances (`app1`, `app2`) behind an Nginx reverse proxy/load balancer ([nginx.conf](../nginx.conf)), all started with a single `docker compose up`.

```bash
docker compose up -d
uv run locust -f loadtest/locustfile.py --host http://localhost:8080 \
  --headless -u 200 -r 20 --run-time 60s
```

**Result:** 200 concurrent users, 23066 requests, **0 failures (0% error rate)**.

| Metric | Value | Originally recorded |
|---|---|---|
| Median response time | 3 ms | 15 ms |
| p95 response time | 7 ms | 110 ms |
| p99 response time | 29 ms | 180 ms |
| Max response time | 145 ms | 285 ms |
| Throughput | ~390 req/s | ~371 req/s |

The latency columns are not a like-for-like comparison and should not be read
as one. The original Silver run measured the Silver build, where `GET /urls`
returned the entire table on every request (577 KB responses — see
[performance.md](performance.md#bottleneck-1-get-urls-returned-the-entire-table));
this re-run measures the current build, which paginates, caches and pools. The
p95 improvement from 110 ms to 7 ms is the Gold work showing up at Silver's
concurrency, not a change in the load balancer.

Throughput barely moved (371 → 390 req/s) because at 200 users with think time
the load generator is the constraint, not the service.

Max response time (145 ms) is well under the 3-second target.

**Evidence of multiple instances (`docker compose ps`):**

```
NAME                                     SERVICE    PORTS
pe-hackathon-template-2026-app1-1        app1       0.0.0.0:5001->5000/tcp
pe-hackathon-template-2026-app2-1        app2       5000/tcp (internal only)
pe-hackathon-template-2026-nginx-1       nginx      0.0.0.0:8080->80/tcp
pe-hackathon-template-2026-postgres-1    postgres   5432/tcp (internal only)
```

**Evidence traffic is actually distributed:** `nginx.conf` adds an `X-Upstream-Addr` response header identifying which backend served each request. Spaced-out requests through `http://localhost:8080` alternate between the two container IPs:

```
X-Upstream-Addr: 172.20.0.4:5000
X-Upstream-Addr: 172.20.0.5:5000
X-Upstream-Addr: 172.20.0.4:5000
X-Upstream-Addr: 172.20.0.5:5000
```

Check this header rather than assuming, and check it *after* any rebuild.
Alternating addresses prove both instances are in rotation; a single address
repeating means one of them is not, which is exactly how the failover bug
presented.

## Gold — optimized (2 instances + load balancer + Redis)

Same `ShortenerUser` workload as Bronze and Silver, at 500 concurrent users, against the fully optimized stack: pagination on `GET /urls`, Redis caching, and pooled database connections.

```bash
docker compose up -d
docker compose exec -T app1 uv run seed.py
# Wait until `docker compose ps` shows both app1 and app2 healthy first.
uv run locust -f loadtest/locustfile.py ShortenerUser --host http://localhost:8080 \
  --headless -u 500 -r 50 --run-time 60s \
  --csv loadtest/results/gold --html loadtest/results/gold.html
```

**Result:** 500 concurrent users, 57,336 requests, **0 failures**, against a 5% ceiling.

| Metric | Value | Originally recorded |
|---|---|---|
| Median response time | 2 ms | 2 ms |
| p95 response time | 23 ms | 15 ms |
| Throughput | ~971 req/s | ~960 req/s |

Per endpoint:

| Endpoint | Requests | Failures | p95 | Avg size |
|---|---|---|---|---|
| `GET /health` | 24,756 | 0 | 21 ms | 16 B |
| `GET /urls` | 16,452 | 0 | 25 ms | 10,732 B |
| `GET /<short_code>` | 8,064 | 0 | 20 ms | 245 B |
| `POST /urls` | 8,064 | 0 | 34 ms | 222 B |

This is the one tier whose original numbers are a true like-for-like
comparison — Gold measured the build this repo still ships. It reproduces:
971 req/s against 960, and a p95 of 23 ms against 15 ms, which is run-to-run
variance on a machine that is also hosting the load generator.

### Tier comparison

| | Bronze | Silver | Gold |
|---|---|---|---|
| Users | 50 | 200 | 500 |
| Throughput | 101 req/s | 390 req/s | **971 req/s** |
| p95 | 11 ms | 7 ms | **23 ms** |
| Error rate | 0% | 0% | **0%** |

Read this table as "the current build at three concurrencies", not as a
history of the project — all three rows were measured on today's code, so the
Bronze and Silver rows no longer show what those tiers scored when they were
built. Throughput triples across the columns because the number of simulated
users triples; with think time in the workload, none of these three runs
saturates the service. The real ceiling is below.

### Pass/fail thresholds

Every run is checked when it finishes and exits non-zero if it missed:

- error rate under 5%, **per endpoint as well as overall**
- p95 under 500 ms

The per-endpoint check exists because an aggregate hid a real bug: 400 failing POSTs among 173,000 requests is 0.23% overall while 11% of POSTs were failing. Details in [performance.md](performance.md#two-bugs-the-testing-found).

### Beyond 500 users

With think time removed and 4 Locust processes, the stack sustained **3,858 req/s** (p95 110 ms) with **1 failed request in 231,585 — 0.0004%**. At that point the two app containers were using ~460% CPU while Postgres sat under 22%: the ceiling is application CPU, not the database. Caching is worth ~31% throughput here — measured against the same build with `CACHE_DISABLED=1`. Full analysis in [performance.md](performance.md).

The single failure was a `502` on a `POST /urls`. It is the known trade-off in
[performance.md](performance.md#known-limits-and-trade-offs): `proxy_next_upstream`
deliberately does not retry non-idempotent requests, so a POST that lands on a
pooled upstream connection the backend has just closed fails instead of being
retried on the other instance. Retrying it could create two URLs.

## Scaling approach

`app1` and `app2` are two separate Docker Compose services built from the same [Dockerfile](../Dockerfile), each running the Flask app under gunicorn and sharing one Postgres instance and one Redis instance. Nginx (`nginx.conf`) is configured with an `upstream` block listing both containers and load-balances between them with its default round-robin algorithm. Only Nginx's port (8080) needs to be exposed externally — client traffic never talks to `app1`/`app2` directly in the scaled setup.

Changes made for Gold:

- **Workers.** 2 sync workers per instance meant an instance could handle only 2 concurrent requests. Now 4 `gthread` workers x 8 threads, because the work is I/O bound (Postgres and Redis round trips).
- **Shared cache.** Both instances point at one Redis, so a value cached by `app1` is a hit on `app2`. A per-instance in-memory cache would halve the hit rate.
- **Connection pooling.** Instances reuse Postgres connections rather than dialling one per request. `max_connections` is per worker *process*, so the ceiling is `instances x workers x max_connections` — 64 here, against a Postgres configured for 150.
- **Upstream health.** `max_fails=2 fail_timeout=10s` ejects a dead instance from the pool, and `proxy_next_upstream` retries idempotent requests against the survivor. Chaos testing confirms a killed instance costs zero failed requests ([failure-modes.md](failure-modes.md)).
- **Upstream addressing.** Ejection only works if Nginx is dialling the right addresses, and it resolves `app1`/`app2` once at startup and keeps the result. Compose restarts Nginx when it updates either app, and `scripts/nginx_upstream_reload.sh` reloads it if the addresses move some other way. This is not a detail — before it was fixed, losing one instance was a total outage ([failure-modes.md](failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process)).
