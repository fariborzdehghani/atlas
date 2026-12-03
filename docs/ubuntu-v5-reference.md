# V5 runtime reference

For installation, follow the [new-instance guide](ubuntu-v5.md) in order.

## Storage and services

- `/opt/atlas`: application, `.env`, logs, caches and generated mapping.
- `/opt/atlas-data`: existing catalog, alias map, original assets and
  registries, read directly without copying or modifying them.
- PostgreSQL: application users, chats, access settings and routing metadata.
- Existing Qdrant: indexed Knowledge text and embeddings.

The API service runs as `atlas`; no separate worker service is required. No separate Gateway service or
OpenWebUI Function installation is required. The app never imports or changes
Knowledge in OpenWebUI. Native uploads remain a separate supported workflow.

Set in `/opt/atlas/.env`:

```dotenv
RAG_BUNDLE_PATH=/opt/atlas-data
RAG_ASSETS_PATH=/opt/atlas-data
RAG_QDRANT_URL=http://127.0.0.1:6345
RAG_QDRANT_MANIFEST=/opt/atlas/data/v5-qdrant.json
```

The asset path accepts a directory containing `assets/` or the asset tree
itself. `atlas` needs read/traverse access; the app requires no write access
there. Original registry SQLite files are read in immutable/read-only mode.
PostgreSQL remains the main application database. Use a dedicated Atlas database, never the existing OpenWebUI database. Bootstrap and migrations reject unrelated application tables.

## Indexed-source mapping

`app.v5_setup map` creates a version-2 manifest from the existing catalog and
selected Qdrant tenants. It does not require `knowledge/` or `READY.json`, and
never reads source Markdown. It matches exact filenames and unique tenant/file
identities, then requires a verified indexed hash to equal the catalog's
`sha256`. Both `metadata.hash` and `metadata.file_hash` are supported. The
standard `metadata.hash` is preferred when its value matches on every point for
that file; existing file-hash-only mappings still work. Mixed fields use a bounded
OR filter so the mapper never accepts only part of a file's inventory.
The fields can legitimately differ because processed-text and original-file
hashes describe different representations. Only a catalog-matching field can
authorize retrieval; an unrelated secondary hash is never used as a fallback.
Missing matching hashes and incomplete inventories fail explicitly. No fuzzy
equipment/source matching is used.

The [OpenWebUI v0.12.5 adapter](https://github.com/open-webui/open-webui/blob/v0.12.5/backend/open_webui/retrieval/vector/dbs/qdrant.py)
indexes `metadata.hash` and `metadata.file_id`. Its
[retrieval handler](https://github.com/open-webui/open-webui/blob/v0.12.5/backend/open_webui/routers/retrieval.py)
computes the hash from indexed text. That hash is not automatically proof of
the original upload's byte hash. The adapter accepts a key only when its
observed digest matches the catalog; it never guesses equivalence from a filename.

Select only V5 prose tenants. Multiple shards can be passed as repeated
`--tenant-id` arguments. A catalog/index revision mismatch requires selecting
the matching existing index/catalog or reindexing through the source-owning
system; this app never silently rewrites the shared data. The manifest is
metadata only and is created exclusively; choose a new filename for a refresh.

## Retrieval and permissions

Qdrant searches filter by exact tenant, file ID and file hash before retrieval.
The selected hash field(s) are recorded in the generated manifest and used in
both pre-search filtering and response validation. Existing version-2 manifests
remain compatible. Regenerate the mapping to select newly supported fields.
The app rechecks returned metadata and current routing/read permissions.
Explicit source/page markers are accepted only inside the catalog's exact
source/page scopes. A clipped fragment without a page marker can be used only
when every original source in its file is allowed; it carries no guessed page.
A narrowed shared-manual request cannot inherit unmarked text from other
original sources. Indexed metadata is trusted as the store's provenance; these
checks do not prove original PDF/OCR accuracy.

Imported V5 records contain catalog metadata only: no local source files,
duplicated corpus text, lexical chunks, ingestion jobs or vector writes.
Figure/table permission records validate their exact IDs against the original
registries and cannot enter prose retrieval. Every asset read rechecks the
user's current Knowledge access and original asset/document/page permissions.
Choose the intended groups on the Atlas library; OpenWebUI user/group
permissions are not automatically copied.

Configure the model endpoints for this Atlas instance. New query
embeddings use the configured query prefix; the embedding model must match the
existing vector space. An unavailable/mismatched index is not a successful
retrieval. There is no local V5 lexical corpus fallback in this mode.

## Automatic registration and on-demand jobs

With `RAG_V5_AUTO_REGISTER=true`, the API runs a finite registration task once
at startup, after administrator bootstrap. It creates **Technical V5** and a
new access group without ordinary members. Administrators can access it;
assign users to that group to share it. `RAG_V5_LIBRARY_ID` explicitly selects
an existing Atlas library instead, preserving its current permissions.

Registration writes only routing/access metadata to Atlas's PostgreSQL
database. Receipts bind catalog/mapping hashes and retain the library ID across
restarts, so repeat startups do not duplicate sources or libraries. Changed
metadata refreshes the same library on the next API start. Failures roll back
the registration and appear in the administration overview and API log.
Retired records are not automatically deleted. For manual operation, set
`RAG_V5_AUTO_REGISTER=false`; the explicit `app.v5_setup register` CLI remains.

No always-running worker, periodic registration loop, timer or cron job is
installed. Upload/reindex requests start finite tasks inside the API; they
finish when queued work is complete. Interrupted jobs resume on the next API
start. Folder sync checks run at startup, on application mutations or on an
explicit check request, respecting the minimum interval; there is no guaranteed
idle-time periodic sync. `python -m app.worker` is an optional one-shot command
that drains current work and exits, not a service.

`RAG_QDRANT_READ_ONLY=true` is the deployment default and overrides saved UI
settings. It blocks vector writes for native uploads as well as V5 sources.
Those uploads can still use Atlas's local PostgreSQL text search. Shared
Qdrant collections/points, the Gateway folder and OpenWebUI services/data are
never changed by registration. No service restart/import is performed on them.

Legacy version-1 mappings remain supported for explicit manual workflows.
Use a version-2 mapping and restart the API to adopt metadata-only registration.
Old source directories are never deleted automatically. Keep the existing
Atlas PostgreSQL URL and encryption key; URL changes do not migrate data.

Code updates use `sudo bash /opt/atlas/deploy/update.sh`. It retires only
the old **Atlas** worker service if installed and restarts only the Atlas
API. OpenWebUI, its Qdrant and Gateway services are untouched. Logs stay in
`/opt/atlas/logs`; systemd/Nginx use normal links to project-local files.

The API unit caps memory at `MemoryMax=2G` to accommodate the large catalog.
This is an upper bound, not a reservation or a measured usage guarantee. Check
actual API memory with `systemctl status atlas-api` after installation.
