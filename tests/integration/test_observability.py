"""Integration tests for structured logging and /metrics (Incident Response Bronze)."""

from unittest.mock import patch

from peewee import OperationalError

from app.database import db


def test_metrics_endpoint_returns_prometheus_text(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.content_type
    body = response.get_data(as_text=True)
    assert "flask_http_request_total" in body
    assert "flask_http_request_duration_seconds_bucket" in body


def test_metrics_works_when_database_is_down(client):
    with patch.object(db.obj, "connect", side_effect=OperationalError("down")):
        response = client.get("/metrics")
    assert response.status_code == 200


def test_requests_are_structured_logged(client, app):
    with patch.object(app.logger, "info") as log_info:
        response = client.get("/health")
    assert response.status_code == 200
    logged_paths = [
        call.args[2]
        for call in log_info.call_args_list
        if call.args and call.args[0].startswith("request method=")
    ]
    assert "/health" in logged_paths


def test_multiproc_env_selects_gunicorn_metrics(monkeypatch, tmp_path):
    """With PROMETHEUS_MULTIPROC_DIR set, metrics aggregate across workers.

    This is the branch that stops a scrape from returning one gunicorn
    worker's private counters — see docs/observability.md.
    """
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))

    import flask

    from app.observability import _build_metrics

    metrics = _build_metrics(flask.Flask(__name__))

    assert type(metrics).__name__ == "GunicornInternalPrometheusMetrics"
    # The endpoint must still be registered on the app — the non-Internal
    # variant silently drops it and serves nothing at /metrics.
    assert "/metrics" in {r.rule for r in metrics.app.url_map.iter_rules()}
