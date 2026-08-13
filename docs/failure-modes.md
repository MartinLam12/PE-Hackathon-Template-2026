# Failure modes

Each scenario documents what can break, what the user sees, and how it was tested.

## Request flow

```mermaid
flowchart TD
    Client[Client request] --> Flask[Flask app]
    Flask --> HealthCheck{endpoint is /health?}
    HealthCheck -->|yes| HealthOK["200 JSON status ok"]
    HealthCheck -->|no| DbConnect[before_request: db.connect]
    DbConnect --> DbFail{connect ok?}
    DbFail -->|no| S503a["503 service_unavailable"]
    DbFail -->|yes| Route[Route handler]
    Route --> Valid{input valid?}
    Valid -->|no| A400["400 bad_request"]
    Valid -->|yes| Found{resource found?}
    Found -->|no| A404["404 not_found"]
    Found -->|yes| Success["200 / 201 / 302"]
    Route --> DbErr{DatabaseError?}
    DbErr -->|yes| S503b["503 service_unavailable"]
    Route --> Unhandled{unhandled exception?}
    Unhandled -->|yes| A500["500 internal_server_error"]
    Success --> Teardown[teardown: db.close]
    A400 --> Teardown
    A404 --> Teardown
    S503a --> Teardown
    S503b --> Teardown
    A500 --> Teardown
```

## Error response map

```mermaid
flowchart LR
    subgraph clientErrors [Client errors]
        E400["400 bad_request"]
        E404["404 not_found"]
    end
    subgraph serverErrors [Server errors]
        E503["503 service_unavailable"]
        E500["500 internal_server_error"]
    end
    BadInput["Missing original_url / bad JSON"] --> E400
    MissingCode["Unknown or inactive short_code"] --> E404
    DbDown["Postgres down or unreachable"] --> E503
    CodeCollision["5 short_code collisions in a row"] --> E503
    Unexpected["Unhandled exception"] --> E500
```

All error responses use the same JSON shape:

```json
{ "error": "<code>", "message": "<human-readable detail>" }
```

---

## Invalid POST body

| Field | Detail |
|-------|--------|
| **What can break** | Client sends empty body, non-JSON, or JSON without `original_url` |
| **What the user sees** | `400` — `{ "error": "bad_request", "message": "original_url is required" }` |
| **How it was tested** | `tests/integration/test_error_handling.py::test_create_url_missing_body_returns_400`, `test_create_url_no_json_returns_400` |

## Unknown short code (lookup)

| Field | Detail |
|-------|--------|
| **What can break** | Client requests a `short_code` that does not exist |
| **What the user sees** | `404` — `{ "error": "not_found", "message": "Short URL not found" }` |
| **How it was tested** | `tests/integration/test_error_handling.py::test_get_unknown_url_returns_404` |

## Unknown or inactive redirect

| Field | Detail |
|-------|--------|
| **What can break** | Redirect target missing, or URL exists but `is_active` is false |
| **What the user sees** | `404` — `{ "error": "not_found", "message": "Short URL not found" }` |
| **How it was tested** | `tests/integration/test_error_handling.py::test_redirect_unknown_code_returns_404`, `test_redirect_inactive_url_returns_404` |

## Database unavailable

| Field | Detail |
|-------|--------|
| **What can break** | Postgres is down or unreachable when a DB-backed route runs |
| **What the user sees** | `503` — `{ "error": "service_unavailable", "message": "Database unavailable" }` |
| **How it was tested** | `tests/integration/test_error_handling.py::test_database_unavailable_returns_503` (mocks `db.connect` to raise `OperationalError`) |

## Health check during DB outage

| Field | Detail |
|-------|--------|
| **What can break** | Postgres is down but load balancer probes `/health` |
| **What the user sees** | `200` — `{ "status": "ok" }` (health skips DB connect) |
| **How it was tested** | `tests/integration/test_error_handling.py::test_health_ok_without_database` |

## Short code collision exhaustion

| Field | Detail |
|-------|--------|
| **What can break** | Random 6-char code collides 5 times in a row on insert |
| **What the user sees** | `503` — `{ "error": "service_unavailable", "message": "Could not create a unique short URL" }` |
| **How it was tested** | `tests/integration/test_url_collisions.py::test_create_url_collision_exhaustion_returns_503` (forces five consecutive `IntegrityError`s), and `::test_create_url_retries_after_short_code_collision` for the recovery path |

```mermaid
flowchart TD
    Post["POST /urls"] --> GenCode[Generate random 6-char code]
    GenCode --> Insert[Insert into urls table]
    Insert --> Collision{IntegrityError?}
    Collision -->|no| Created["201 created"]
    Collision -->|yes| RetryCount{retries less than 5?}
    RetryCount -->|yes| GenCode
    RetryCount -->|no| Exhausted["503 Could not create unique short URL"]
```

## Process crash / restart

| Field | Detail |
|-------|--------|
| **What can break** | The gunicorn master dies, or a container is killed |
| **What the user sees** | Nothing, if more than one instance is running — Nginx routes to the survivor while Docker restarts the dead instance |
| **How it was tested** | Automated chaos test, Scenario A — see [Chaos testing](#chaos-testing) |

This is true *provided Nginx is dialling the addresses the app containers
actually have*. For thirteen days it was not, and the same fault took the whole
service down instead — see the next section, which is the one to read first.

## Nginx caches upstream addresses for the life of the process

| Field | Detail |
|-------|--------|
| **What can break** | Any recreate of `app1`/`app2` — `docker compose up --build` is enough — while the Nginx container keeps running |
| **What the user sees** | A **total outage**: `502` on every request, including while an app instance is perfectly healthy. Not degradation, not halved capacity |
| **How it was tested** | Reproduced by parking an unrelated container on `app1`'s old IP, recreating `app1` onto a new one, and stopping `app2`. Before the fix: `502` x 20. After: `200` x 20 |

**This is the most severe failure mode in this document**, and it was live in
the repo, undetected, while every other row here was being written and
verified.

### What happened

Open-source Nginx resolves the hostnames in an `upstream` block **once**, when
a worker process starts, and holds those addresses for the life of that
process. There is no way to make it re-resolve them: the `resolve` parameter
that would is an Nginx Plus feature.

The Nginx container had 13 days of uptime. `app1` and `app2` had been recreated
during a rebuild in that window and had new IPs. The addresses Nginx still held
had since been handed to monitoring containers, which do not listen on port
5000. So:

```
nginx dials 172.20.0.4 -> now webhook-bridge -> connection refused
nginx dials 172.20.0.5 -> now cadvisor       -> connection refused
app2 actually at 172.20.0.8                  -> never dialled
```

Both "upstreams" failed, `max_fails=2` ejected both, and every request got
`no live upstreams` — with a healthy instance sitting right there:

```
[error] 26#26: connect() failed (111: Connection refused) while connecting to
        upstream, upstream: "http://172.20.0.4:5000/health"
[warn]  26#26: upstream server temporarily disabled while connecting to
        upstream, upstream: "http://172.20.0.4:5000/health"
[error] 23#23: *42398 no live upstreams while connecting to upstream,
        upstream: "http://shortener/health", host: "localhost:8080"
```

### Why it hid for so long

Two reasons, both worth internalising.

**It only appears after a recreate.** A fresh `docker compose up` resolves
correctly and works perfectly. The system looks fine for exactly as long as
nothing has been recreated since Nginx booted. Every chaos run and every load
test in this repo happened to be taken in that state, which is why they all
passed and why their numbers were not corrupted.

**Failover is the only thing that exercises it.** With both instances up and
their addresses wrong, requests still fail — but Nginx retries the other
address, which is also wrong, and the eventual `502` looks like an application
error. It was only when one instance was deliberately stopped that the failure
became unmissable. **A load balancer that has never had to fail over has not
been tested**, and neither has one whose last test predates its last rebuild.

The monitoring stack did not cause this. It only revealed it, by claiming the
vacated IPs. Any container recreate breaks failover.

### The fix

Two mechanisms, in [`docker-compose.yml`](../docker-compose.yml) and
[`scripts/nginx_upstream_reload.sh`](../scripts/nginx_upstream_reload.sh),
because neither covers everything alone:

1. Nginx declares `depends_on: {app1, app2}` with `restart: true`, so Compose
   stops Nginx, recreates the apps, and starts Nginx again. A plain
   `docker compose up --build` cannot leave a stale resolution behind.
2. A watcher in the Nginx container reloads it when the app tier's addresses
   change. `depends_on` only fires when Compose updates the apps as part of a
   run that also selects Nginx; a targeted `docker compose up -d
   --force-recreate app1` never considers dependents — and that is the cache
   A/B workflow in [performance.md](performance.md#reproducing). The watcher
   covers that case, and anything else that moves a container, within ~5s.

Both keep the `upstream` block, which is the point: the alternative fix —
`resolver` plus a variable in `proxy_pass` to re-resolve per request — was
implemented, measured, and rejected because it bypasses the `upstream` block
and costs 2.2x throughput. That measurement is in
[performance.md](performance.md#what-upstream-keepalive-is-worth).

### What this does not fix

A reload cannot help if Nginx never learns the addresses moved. The watcher
polls every 5 seconds and deliberately does nothing while either instance is
unresolvable, so a container that moves *while another is down* is picked up
when the second one returns, not before. In exchange it never reloads against
a config Nginx cannot parse.

### Detecting it

`X-Upstream-Addr` on any response names the backend that served it. Two
addresses alternating means both instances are in rotation; one address
repeating, or `502`s with `no live upstreams` in `docker compose logs nginx`,
means they are not.

```bash
for i in $(seq 1 6); do
  curl -s -o /dev/null -D - localhost:8080/health | grep -i x-upstream-addr
done
```

## Gunicorn worker death

| Field | Detail |
|-------|--------|
| **What can break** | A single gunicorn worker is killed (OOM, segfault, manual kill) |
| **What the user sees** | Nothing — the master respawns the worker; the container never exits |
| **How it was tested** | Automated chaos test, Scenario C |

## Cache (Redis) unavailable

| Field | Detail |
|-------|--------|
| **What can break** | Redis is down or unreachable |
| **What the user sees** | Correct responses, slightly slower — every read falls through to Postgres |
| **How it was tested** | Automated chaos test, Scenario D; and `tests/integration/test_caching.py::test_cache_outage_degrades_to_the_database` |

The cache is an optimisation, never a source of truth. Flask-Caching's `@cache.cached` decorator falls back to calling the view when the backend raises, so a cache outage costs latency rather than availability — provided debug mode is off (see below).

## Stale pooled database connections

| Field | Detail |
|-------|--------|
| **What can break** | Postgres restarts while the app holds pooled connections to it. The handles survive client-side but their server is gone |
| **What the user sees** | Previously: one `503` per dead connection. Now: nothing — the first error evicts every idle connection so the pool refills with live ones |
| **How it was tested** | `docker compose restart postgres` with a warm pool of 47 connections, then 30 consecutive requests — 30/30 returned 200. Before the fix the same test returned `503 503 200 200 ...` |

Fixed by calling `db.close_idle()` from the `OperationalError`/`InterfaceError` handler in [app/__init__.py](../app/__init__.py). `close_idle()` and not `close_all()`, because in-use connections belong to other in-flight requests. Detail in [performance.md](performance.md#stale-pooled-connections-found-by-chaos-testing).

## Seeded ids desynchronise the Postgres sequence

| Field | Detail |
|-------|--------|
| **What can break** | The seed CSVs supply explicit `id` values, and Postgres does not advance a serial sequence for rows that bring their own id |
| **What the user sees** | Previously: every `POST /urls` returned `503` on a freshly seeded database until the sequence burned past the seeded ids. Now: nothing |
| **How it was tested** | Seed a clean database, then POST. Before the fix: `503 503 503`. After: `201 201 201`, with `sequence_at` matching `max(id)` |

`sync_sequence()` in [seed.py](../seed.py) calls `setval` on each table's sequence after loading. Found by load testing — and it nearly escaped, because 400 failing POSTs among 173,000 requests is 0.23% overall, well inside the 5% error budget, while 11% of POSTs were failing. The load test thresholds now check per endpoint as well as in aggregate.

## Debug mode turns a cache blip into a 500

| Field | Detail |
|-------|--------|
| **What can break** | Flask-Caching only swallows backend errors when `app.debug` is False. In debug mode it re-raises, so an unreachable Redis becomes a `500` instead of a fallback to Postgres |
| **What the user sees** | With debug off (the deployed configuration): correct responses served from Postgres. With debug on: `500` on cached routes |
| **How it was tested** | Chaos Scenario D, plus `tests/integration/test_caching.py::test_cache_outage_degrades_to_the_database`, which pins `DEBUG=False` |

This bit us for real: there was no `.dockerignore`, so `COPY . .` baked the developer's local `.env` — including `FLASK_DEBUG=true` — into the image, and every container ran with debug on. [.dockerignore](../.dockerignore) fixes it. Debug must be off in production regardless; the Werkzeug debugger allows remote code execution.

## Chaos testing

[chaos/chaos_test.sh](../chaos/chaos_test.sh) runs four failure scenarios against the Docker Compose stack and prints a timestamped transcript. The committed output of the most recent run is [chaos/results/chaos-run.log](../chaos/results/chaos-run.log).

```bash
docker compose up -d --build
docker compose exec -T app1 uv run seed.py
# Wait until `docker compose ps` shows app1 and app2 healthy.
./chaos/chaos_test.sh 2>&1 | tee chaos/results/chaos-run.log
```

Each scenario runs a background poller against the load balancer every 0.2s and reports how many requests failed while the fault was active.

### Results (2026-08-13)

| # | Fault injected | Expected | Observed |
|---|---|---|---|
| **A** | `kill -QUIT 1` inside `app1` (kills the gunicorn master) | LB serves from `app2`; Docker restarts `app1` | `RestartCount` 0 -> 1, healthy again after ~5s, **45/45 polled requests returned 200** |
| **B** | `docker compose stop postgres` | `503` JSON on DB routes, `/health` stays `200`, no crash | `GET /urls` -> `503 service_unavailable`, `/health` -> `200`, both containers stayed up, recovered ~2s after restart |
| **C** | `kill -9` a gunicorn worker | Master respawns it, no requests lost | 5 gunicorn processes before and after, container never exited, **40/40 polled requests returned 200** |
| **D** | `docker compose stop redis` | Reads fall through to Postgres | redirect -> `302`, `/urls` -> `200`, `/urls/<code>` -> `200`, `POST /urls` -> `201`, **18/18 polled requests returned 200**, recovered ~6s |

Scenario A is the one that matters here, and it is worth being precise about
what it proves and what it does not. It kills the application *process* inside
a container that keeps its IP address, so it exercises `max_fails` ejection —
not stale DNS. It passed throughout the thirteen days the load balancer was
broken. Verifying failover after a rebuild needs the explicit check in
[Detecting it](#detecting-it) above.

### Chaos recovery sequence (Scenario A)

```mermaid
sequenceDiagram
    participant Client
    participant Nginx
    participant App1 as app1
    participant App2 as app2
    participant Docker

    Client->>Nginx: GET /health (continuous poll)
    Nginx->>App1: round-robin
    App1-->>Client: 200

    Note over App1: SIGQUIT kills gunicorn master
    App1-->>Docker: container exits

    Client->>Nginx: GET /health
    Nginx->>App2: app1 ejected after max_fails
    App2-->>Client: 200 (no failed requests)

    Docker->>App1: restart policy: unless-stopped
    App1-->>Docker: healthy after ~5s
    Nginx->>App1: back in rotation
```

### Two things worth knowing before an incident

Both were discovered the hard way while building this test, and both make a chaos test silently pass while proving nothing:

1. **`kill` is a shell builtin, not an executable.** `docker compose exec app1 kill -9 1` fails with `executable file not found in $PATH`. It has to go through `sh -c`.
2. **SIGKILL is not delivered to PID 1 from inside its own PID namespace.** The kernel shields a namespace's init process from signals sent by its own members unless a handler is installed, so `kill -9 1` inside a container does *nothing*. SIGQUIT works because gunicorn installs a handler for it. To kill PID 1 outright you have to signal from outside, with `docker kill`.

Related: `docker kill` and `docker stop` both mark a container as manually stopped, so `restart: unless-stopped` will *not* bring it back. Verified — `docker kill` left `RestartCount` at 0. The restart policy fires when the process dies on its own, which is what Scenario A does.

## CI gate

| Field | Detail |
|-------|--------|
| **What can break** | Tests fail on push or pull request |
| **What the user sees** | GitHub Actions CI job fails; deployment must not proceed |
| **How it was tested** | `.github/workflows/ci.yml` runs `uv run pytest --cov=app`. Enable **Require status checks to pass** for the `test` job in branch protection to block deploys on failure. |

```mermaid
flowchart LR
    Push[Push or PR] --> CI[GitHub Actions test job]
    CI --> Pytest[uv run pytest --cov=app]
    Pytest --> Pass{all tests pass?}
    Pass -->|yes| MergeOK[Merge / deploy allowed]
    Pass -->|no| Blocked[CI red — block deploy]
```
