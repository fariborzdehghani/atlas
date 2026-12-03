#!/usr/bin/env bash
set -euo pipefail
cd /opt/atlas
mkdir -p .work .cache/pip .cache/npm
install -d -o atlas -g "$(id -gn atlas)" data data/tmp logs
export TMPDIR=/opt/atlas/data/tmp
export PIP_CACHE_DIR=/opt/atlas/.cache/pip
export npm_config_cache=/opt/atlas/.cache/npm
# No database or filesystem backups are created by this workflow.
flock -n /opt/atlas/.work/update.lock bash -c '
    set -euo pipefail
    cd /opt/atlas
    git pull --ff-only origin main
    if systemctl is-active --quiet atlas-worker.service; then
        systemctl stop atlas-worker.service
    fi
    if systemctl is-enabled --quiet atlas-worker.service; then
        systemctl disable atlas-worker.service
    fi
    .venv/bin/pip install -q -r backend/requirements.lock
    cd frontend
    npm ci --no-audit --no-fund
    npm run build
    cd ../backend
    set -a
    source /opt/atlas/.env
    set +a
    runuser -u atlas -- ../.venv/bin/alembic upgrade head
    systemctl daemon-reload
    systemctl restart atlas-api
    curl --retry 10 --retry-connrefused --retry-delay 1 --fail --silent http://127.0.0.1:8781/api/health
'
