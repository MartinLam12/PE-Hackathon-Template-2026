# Test coverage

Generated from `uv run pytest --cov=app --cov-report=term-missing`.

**57 tests, 100% coverage** (CI gate: 90%) — exceeds Reliability Silver (50%) and Gold (70%) targets.

| Module | Coverage |
|---|---|
| `app/*` | 100% |

## Suite layout

| Directory | Scope |
|---|---|
| `tests/unit/` | Model constraints, `/health`, cache config, ProxyFix |
| `tests/integration/` | Full HTTP stack: URLs, pagination, caching, errors, collisions, observability |

```bash
uv run pytest --cov=app --cov-report=term-missing
```

CI enforces `fail_under = 90` in [`pyproject.toml`](../pyproject.toml), not
100. The suite covers every line today, but pinning the gate to the current
number turns one uncovered line in an unrelated change into a red build, which
teaches people to delete tests rather than write them.

## Known gaps

Coverage is a statement count, not a proof, so the honest gaps are the ones it
cannot show:

- **No test exercises two instances behind Nginx.** Everything here runs
  against a single app in-process. Load balancing, failover and upstream
  ejection are covered by [chaos testing](failure-modes.md#chaos-testing)
  instead — which is how the failure in
  [nginx caches upstream addresses](failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process)
  escaped the suite entirely.
- **Redis is faked in tests.** The cache-outage path is tested by making the
  backend raise; it does not test a real Redis becoming unreachable mid-flight.
  Chaos Scenario D covers that.
- **Postgres is real but single-connection.** Pool exhaustion and stale pooled
  connections are not unit-testable here; both were found by load and chaos
  testing, not by pytest.
