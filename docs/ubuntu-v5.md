# New Ubuntu instance

Run the steps in order using a dedicated Linux service user named `atlas`.
PostgreSQL is required. The optional V5 examples assume you have provided assets
in `/opt/atlas-data` and a dedicated Qdrant endpoint at `127.0.0.1:6345`.

## 1. Check prerequisites

Install Git, Python 3.12+ with venv support, Node.js 24+, PostgreSQL and Nginx.
Use a separate hostname for Atlas so OpenWebUI keeps its existing site.
Run the remaining commands in the same root shell:

```bash
sudo -i
adduser --system --group --no-create-home atlas
```

## 2. Clone and install dependencies

```bash
git clone https://github.com/fariborzdehghani/atlas.git /opt/atlas
cd /opt/atlas
install -d -m 0750 -o atlas -g "$(id -gn atlas)" data data/tmp data/sync logs
mkdir -p .cache/pip .cache/npm acme
install -d -m 0700 tls
export TMPDIR=/opt/atlas/data/tmp
export PIP_CACHE_DIR=/opt/atlas/.cache/pip
export npm_config_cache=/opt/atlas/.cache/npm
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.lock
```

## 3. Create the PostgreSQL database

```bash
sudo -u postgres createuser --pwprompt atlas
sudo -u postgres createdb --owner=atlas atlas
```

`atlas` here is a database role, not a new Linux user. If a suitable database
already exists, use its connection details instead. Use a dedicated Atlas
database; never point this URL at the OpenWebUI database.

## 4. Configure the application

```bash
install -m 0640 -o root -g "$(id -gn atlas)" backend/.env.example .env
.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
nano /opt/atlas/.env
```

Set the generated `RAG_SECRET_KEY`, public HTTPS URL, and a unique
`RAG_BOOTSTRAP_PASSWORD` for the first administrator. URL-encode special
characters in the database password:

```dotenv
RAG_DATABASE_URL=postgresql+psycopg://atlas:YOUR_PASSWORD@127.0.0.1:5432/atlas
RAG_DATA_DIR=/opt/atlas/data
RAG_BUNDLE_PATH=/opt/atlas-data
RAG_ASSETS_PATH=/opt/atlas-data
RAG_QDRANT_URL=http://127.0.0.1:6345
RAG_QDRANT_MANIFEST=/opt/atlas/data/v5-qdrant.json
RAG_QDRANT_READ_ONLY=true
RAG_V5_AUTO_REGISTER=true
RAG_V5_LIBRARY_NAME='Technical V5'
```

Set the endpoints, exact model names and keys for the provider accounts Atlas
will use. For vector reuse, match the embedding model and query prefix to the
index. Replace `atlas.example.com` in the Nginx example with your Atlas hostname.

## 5. Map the existing Qdrant Knowledge

Use `/opt/atlas-data` directly. Its `catalog.json`, `asset-aliases.json`
and `assets/` stay there. Do not copy them into the app, and do not upload or
copy `knowledge/` or `READY.json` for this setup. Knowledge text is already
indexed in Qdrant. `atlas` needs read/traverse access to the existing folder.

```bash
cd /opt/atlas/backend
../.venv/bin/python -m app.v5_setup inspect
../.venv/bin/python -m app.v5_setup map \
  --collection open-webui_knowledge \
  --tenant-id YOUR_V5_TEXT_KB_ID \
  --output /opt/atlas/data/v5-qdrant.json
chown root:"$(id -gn atlas)" /opt/atlas/data/v5-qdrant.json
chmod 0640 /opt/atlas/data/v5-qdrant.json
```

Select V5 prose tenant IDs shown by `inspect`. Repeat `--tenant-id ID` for
additional V5 prose libraries. The generated file contains metadata mappings
only. Both `metadata.hash` and `metadata.file_hash` are supported; the standard
`hash` field is preferred when available throughout the file. Indexed hashes
must match the catalog; unverifiable revisions fail
explicitly. Neither the Gateway directory nor Qdrant is modified.

## 6. Build, migrate and start

```bash
cd /opt/atlas/frontend
npm ci --no-audit --no-fund
npm run build
cd ../backend
sudo -u atlas /opt/atlas/.venv/bin/alembic upgrade head
systemctl link --force /opt/atlas/deploy/atlas-api.service
systemctl daemon-reload
systemctl enable --now atlas-api
curl --fail http://127.0.0.1:8781/api/health
```

Do not start `atlas-qdrant.service`; use the existing Qdrant instance.
Application logs are in `/opt/atlas/logs`.

## 7. Enable the web address

Put the valid certificate and key in `/opt/atlas/tls/fullchain.pem` and
`privkey.pem`. Keep the key root-readable only and configure renewal for these
paths. Then create a project-local Nginx configuration:

```bash
cp /opt/atlas/deploy/nginx.conf /opt/atlas/data/nginx.conf
nano /opt/atlas/data/nginx.conf
ln -s /opt/atlas/data/nginx.conf /etc/nginx/sites-enabled/atlas
nginx -t && systemctl reload nginx
```

Set `server_name` to the same hostname as `RAG_PUBLIC_URL`. This adds a separate
site; leave the existing OpenWebUI site intact. Systemd/Nginx use normal OS links
while application files remain in the project.

## 8. Sign in and test

The API automatically registers V5 once at startup using the mapping from step
5. Sign in and open the Knowledge page: **Technical V5** appears automatically.
No library creation, ID copying or registration command is needed.

The new library is restricted to administrators until you assign users to its
new group whose name starts with **Technical V5 access**. For an existing library, set
`RAG_V5_LIBRARY_ID` to its Atlas ID before startup; its permissions stay intact.
Registration status/errors are visible on the administration overview.

Test chat, a table and a figure. You can change the administrator password from
the account page after signing in. Setup writes only Atlas metadata; it never
copies the Gateway data, writes Qdrant or changes/restarts OpenWebUI.

Uploads run on demand inside the API and finish when the queue is empty.
There is no polling worker. If the mapping/catalog changes, restart only the
Atlas API to run the automatic registration again.

For later code updates: `sudo bash /opt/atlas/deploy/update.sh`.
See the [reference](ubuntu-v5-reference.md) for V5 refreshes and existing-data
migration. Catalog and indexed Knowledge revisions must have matching file hashes.
