"""Structured logging and Prometheus metrics (Incident Response — Bronze).

Metrics come from prometheus-flask-exporter. Under gunicorn each worker is a
separate process with its own in-memory registry, so a scrape would otherwise
return whichever worker happened to answer — a counter that jumps around and
looks like a reset to Prometheus. Setting PROMETHEUS_MULTIPROC_DIR switches
prometheus_client into multiprocess mode, where workers write to shared mmap
files and a scrape aggregates across all of them. See gunicorn.conf.py for the
directory lifecycle and the child_exit hook.
"""

import logging
import os
import sys
import time

from flask import g, request


def _sanitize_log_value(value: str) -> str:
    """Strip control characters that could forge log records."""
    return value.replace("\r", "").replace("\n", "")


def configure_logging(app):
    """Structured logs: timestamp, level, logger name, message."""
    log_level = logging.DEBUG if app.debug else logging.INFO

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    app.logger.handlers.clear()
    app.logger.addHandler(handler)
    app.logger.setLevel(log_level)
    app.logger.propagate = False

    # gunicorn.access is deliberately absent: the after_request hook below logs
    # every request in a richer format, and gunicorn.conf.py turns the access
    # log off. Reattaching it here would double every line.
    for logger_name in ("werkzeug", "gunicorn.error"):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.addHandler(handler)
        logger.setLevel(log_level)
        logger.propagate = False


def _build_metrics(app):
    """Return a PrometheusMetrics instance suited to the current process model."""
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        # *Internal*, not plain GunicornPrometheusMetrics: the latter forces
        # path=None and expects a separate metrics port. This one keeps
        # /metrics on the app itself, so the scrape config stays as-is.
        from prometheus_flask_exporter.multiprocess import (
            GunicornInternalPrometheusMetrics,
        )

        return GunicornInternalPrometheusMetrics(
            app, path="/metrics", group_by="endpoint"
        )

    from prometheus_flask_exporter import PrometheusMetrics

    return PrometheusMetrics(app, path="/metrics", group_by="endpoint")


def init_observability(app):
    """Wire logging, request tracing, and metrics into the Flask app."""
    configure_logging(app)
    _build_metrics(app)

    @app.before_request
    def _observability_start_timer():
        g._request_started_at = time.perf_counter()

    @app.after_request
    def _observability_log(response):
        duration_ms = (
            time.perf_counter() - g.get("_request_started_at", time.perf_counter())
        ) * 1000

        app.logger.info(
            "request method=%s path=%s endpoint=%s status=%s duration_ms=%.2f",
            request.method,
            _sanitize_log_value(request.path),
            request.endpoint or "unknown",
            response.status_code,
            duration_ms,
        )
        return response
