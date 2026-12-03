#!/usr/bin/env bash
# Publish static UI assets while active uploads and ingestion keep running.
set -euo pipefail
cd /opt/atlas
mkdir -p .work/tmp .cache/npm
export TMPDIR=/opt/atlas/.work/tmp
export npm_config_cache=/opt/atlas/.cache/npm
exec 9>/opt/atlas/.work/update.lock
flock -n 9
git pull --ff-only origin main
stage=$(mktemp -d /opt/atlas/.work/web.XXXXXX)
[[ "$stage" == /opt/atlas/.work/web.* ]]
trap 'rm -rf -- "$stage"' EXIT
git archive HEAD frontend | tar -xf - -C "$stage"
cd "$stage/frontend"
npm ci --no-audit --no-fund
RAG_CONFIG_FILE=/opt/atlas/.env npm run build
export RAG_WEB_STAGE="$stage/frontend/out"
/opt/atlas/.venv/bin/python - <<'PY'
import os
import shutil
import tempfile
from pathlib import Path

source = Path(os.environ['RAG_WEB_STAGE']).resolve()
target = Path('/opt/atlas/frontend/out').resolve()
assert source.is_relative_to('/opt/atlas/.work') and (source / 'index.html').is_file()
assert target == Path('/opt/atlas/frontend/out')
# Hashed assets go first. Retain prior assets for clients with an open app.
# Replace each route file atomically once all its new assets are available.
files = sorted(source.rglob('*'), key=lambda p: (p.suffix in {'.html', '.txt'}, str(p)))
for item in files:
    if not item.is_file():
        continue
    relative = item.relative_to(source)
    destination = target / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if relative.parts[:2] == ('_next', 'static') and destination.is_file():
        continue
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copyfile(item, temporary)
        temporary.chmod(0o644)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
print('Frontend published. Upload API and ingestion worker were not restarted.')
PY
curl --fail --silent http://127.0.0.1:8781/api/health
