#!/usr/bin/env bash
set -euo pipefail

# Run with sudo so Git, npm and systemctl share the required privileges.
update_app() {
    cd /opt/atlas
    mkdir -p .work
    exec 9>.work/update.lock
    if ! flock -n 9; then
        printf '%s\n' 'Another Atlas update is running.' >&2
        return 1
    fi

    git pull --ff-only origin main
    cd frontend
    npm ci
    npm run build
    systemctl restart atlas-api
}

# Parse the whole function before Git can update this script on disk.
update_app
