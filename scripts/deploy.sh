#!/usr/bin/env bash
# Streamed over SSH by .github/workflows/deploy.yml.
set -euo pipefail

die() {
    echo "GetLink: $*" >&2
    exit 1
}

compose() {
    "${engine[@]}" compose "$@"
}

running_workers() {
    compose ps --status running -q worker | wc -l
}

# Check the proxy path as well as the API, Redis and RQ worker registrations.
verify() {
    local attempt
    for attempt in {1..12}; do
        if [[ $(running_workers) == "$workers" ]] && compose exec -T api python -c '
import json
import sys
import urllib.request
from app.config import db
from rq import Worker

sys.tracebacklimit = 0
with urllib.request.urlopen("http://nginx:8080/api/v1/health", timeout=5) as response:
    healthy = json.load(response).get("success") is True
sys.exit(0 if healthy and Worker.count(connection=db) >= int(sys.argv[1]) else 1)
' "$workers"; then
            echo "GetLink healthy with $workers worker(s)."
            return 0
        fi
        echo "Waiting for GetLink ($attempt/12)..."
        sleep 3
    done
    return 1
}

start_stack() {
    compose up -d --no-build --wait --wait-timeout 180 --scale "worker=$workers"
    # Git may replace the inode of this single-file bind mount.
    if [[ $nginx_changed == yes ]]; then
        compose up -d --no-build --no-deps --force-recreate --wait nginx
    fi
    verify
}

rollback() {
    local status=$1
    trap - EXIT
    echo "Deployment failed. Restoring $previous." >&2
    [[ $(git rev-parse HEAD) == "$target" && -z $(git status --porcelain) ]] ||
        die "Checkout changed during deployment. Inspect the VPS before restoring."
    git reset --keep "$previous"
    "${engine[@]}" image tag "$old_image" vuiz-getlink:local
    if [[ $rollout_started == yes ]]; then
        start_stack
    fi
    echo "Restored $previous." >&2
    exit "$status"
}

main() {
    target=${1:-}
    mode=${2:-}
    [[ $target =~ ^[0-9a-f]{40}$ && ( $mode == check || $mode == deploy ) ]] ||
        die "Expected a full Git SHA and check or deploy."
    cd "$HOME/App/getlink.vuiz.net"
    export GIT_TERMINAL_PROMPT=0
    export GIT_SSH_COMMAND='ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ConnectTimeout=15'

    if [[ $mode == deploy ]]; then
        exec 9>.git/getlink-deploy.lock
        flock -n 9 || die "Another deployment is running."
    fi
    [[ $(git branch --show-current) == main ]] || die "Expected the main branch."
    [[ -z $(git --no-optional-locks status --porcelain) ]] || die "The VPS checkout is not clean."
    [[ -s .env ]] || die "Expected an existing .env."
    git check-ignore -q .env || die "The .env file must be ignored by Git."
    previous=$(git rev-parse HEAD)
    engine=(docker)
    if ! docker info >/dev/null 2>&1; then
        engine=(sudo -n docker)
    fi
    compose version
    compose config --quiet
    workers=$(running_workers)
    if (( workers < 1 )); then workers=1; fi
    echo "Current VPS revision: $previous"

    if [[ $mode == check ]]; then
        git ls-remote --exit-code origin refs/heads/main
        verify
        return
    fi

    git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
    if [[ $(git rev-parse refs/remotes/origin/main) != "$target" ]]; then
        echo "Skipping stale run. origin/main is no longer $target."
        return
    fi
    git merge-base --is-ancestor "$previous" "$target" || die "Cannot fast-forward main."
    api=$(compose ps -q api)
    [[ -n $api ]] || die "No running API to use for rollback."
    old_image=$("${engine[@]}" inspect --format '{{.Image}}' "$api")
    "${engine[@]}" image tag "$old_image" vuiz-getlink:previous
    nginx_changed=no
    git diff --quiet "$previous" "$target" -- docker/nginx.conf || nginx_changed=yes
    rollout_started=no
    git merge --ff-only --no-overwrite-ignore "$target"
    trap 'rollback "$?"' EXIT
    compose config --quiet
    compose build api
    if [[ $nginx_changed == yes ]]; then
        compose run --rm --no-deps -T nginx nginx -t
    fi
    rollout_started=yes
    start_stack
    trap - EXIT
    echo "Deployed $target."
}

# Keep Git and Compose from consuming the rest of the SSH input stream.
main "$@" </dev/null
