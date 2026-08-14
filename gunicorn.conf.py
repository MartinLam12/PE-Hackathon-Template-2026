"""Gunicorn configuration.

Two jobs, both about making metrics and logs correct under multiple workers:

1. PROMETHEUS_MULTIPROC_DIR must exist and be empty when the master boots, and
   each worker's files must be reaped when it dies. Without the child_exit hook
   a restarted worker leaves its old counters behind and totals drift upward.

2. The access log is off. app/observability.py already logs every request with
   endpoint and duration; gunicorn's own line would duplicate it in a second,
   less useful format.
"""

import os
import shutil

accesslog = None
errorlog = "-"

_multiproc_dir = os.environ.get("PROMETHEUS_MULTIPROC_DIR")


def on_starting(server):
    """Start from a clean multiprocess metric directory."""
    if not _multiproc_dir:
        return
    shutil.rmtree(_multiproc_dir, ignore_errors=True)
    os.makedirs(_multiproc_dir, exist_ok=True)


def child_exit(server, worker):
    """Drop a dead worker's metric files so its counters stop being collected."""
    if not _multiproc_dir:
        return
    from prometheus_client import multiprocess

    multiprocess.mark_process_dead(worker.pid)
