#!/bin/sh
# Reload nginx when the app tier's IP addresses change.
#
# Open-source nginx resolves the hostnames in an `upstream` block once, when a
# worker starts, and holds those addresses for the life of the process — the
# `resolve` parameter that would re-resolve them is an nginx Plus feature. So a
# long-lived nginx container plus a recreated app container equals nginx
# dialling an address that now belongs to something else, both backends ejected
# by max_fails, and "no live upstreams" while the app tier is perfectly
# healthy. That failure took the whole service down; see
# docs/failure-modes.md#nginx-caches-upstream-addresses-for-the-life-of-the-process.
#
# docker-compose.yml already restarts this container whenever Compose updates
# app1 or app2, which covers `docker compose up`. It does NOT cover a recreate
# that names services explicitly (`docker compose up -d --force-recreate app1`),
# because Compose then only looks at the named service and its dependencies,
# never its dependents. This watcher is the backstop for that case and for
# anything else that moves a container out from under us.
#
# A reload and not a restart: nginx starts new workers with the new addresses
# and lets the old ones finish their in-flight requests, so re-resolving costs
# no dropped connections. That is what lets us keep the `upstream` block, and
# with it keepalive and max_fails — worth 2.2x throughput over re-resolving per
# request through a variable in proxy_pass (docs/performance.md).
#
# Runs from /docker-entrypoint.d, so it must background itself and exit 0:
# the image's entrypoint runs these in sequence and only then execs nginx.

set -eu

UPSTREAM_HOSTS=${UPSTREAM_HOSTS:-"app1 app2"}
UPSTREAM_POLL_SECONDS=${UPSTREAM_POLL_SECONDS:-5}

log() { echo "[upstream-reload] $*"; }

# Every upstream address, or non-zero if any name failed to resolve. A partial
# reading is worse than none: it cannot be told apart from a real move, and
# acting on it would reload against a config nginx cannot parse.
resolve_upstreams() {
    for host in $UPSTREAM_HOSTS; do
        addrs=$(getent ahostsv4 "$host" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ',')
        [ -n "$addrs" ] || return 1
        echo "$host=$addrs"
    done
}

watch_upstreams() {
    # `nginx -s reload` needs the master's pid file, which does not exist until
    # after the entrypoint execs nginx.
    while [ ! -s /var/run/nginx.pid ]; do sleep 1; done

    # Whatever nginx resolved at startup is the baseline.
    known=$(resolve_upstreams || true)

    while sleep "$UPSTREAM_POLL_SECONDS"; do
        # An instance is down. Not a move — leave the baseline alone and wait
        # for it to come back, so we compare against what nginx actually holds.
        current=$(resolve_upstreams) || continue

        if [ -z "$known" ]; then
            known=$current
            continue
        fi

        if [ "$current" != "$known" ]; then
            log "app tier moved: [$known] -> [$current], reloading"
            if nginx -s reload; then
                known=$current
            else
                log "reload failed, will retry in ${UPSTREAM_POLL_SECONDS}s"
            fi
        fi
    done
}

watch_upstreams &
log "watching $UPSTREAM_HOSTS every ${UPSTREAM_POLL_SECONDS}s"
