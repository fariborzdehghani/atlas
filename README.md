# Atlas / اطلس

Persian enterprise knowledge workspace with a ChatGPT-style interface. Next.js
exports the frontend as static assets; **all backend behavior is Python**:
FastAPI, SQLAlchemy, PostgreSQL, native session authentication, OIDC SSO,
document ingestion, streaming chat, scoped retrieval and exact source assets.
Run development commands from the repository root, which contains `backend/` and `frontend/`. In the local Atlas workspace, this repository is the `source/` directory. Windows deployment packages are kept separately in the sibling `deploy/` directory.

## Modules

The router, table tools and figure viewer retain their independent runtime
configuration. Document permissions apply to each capability.

The native orchestrator is `backend/app/retrieval.py`. Its
routing and asset workflow follow Fariborz's **Technical Knowledge RAG
v5.0.0-alpha.3**, adapted to the application's native backend. The original
Gateway routing/registry helpers remain under `backend/app/domain/`. See
[the native v5 adaptation](docs/native-v5.md) for behavior and validation. There is no
dependency on OpenWebUI request hooks, its database, or Authentik.
OpenWebUI HTML iframe delivery is replaced with authenticated image/table APIs.
The historical renderer helper remains an unused dependency of the read-only
registry library and is never sent to the browser.

Routing is LLM-first with verified user context, deterministic grounding,
site/equipment boundaries and conservative fallback. Unknown equipment is not
silently substituted. Asset aliases retain their immutable exported identity.
Tables return exact strings; figures show original images and never estimate
curve values. Six-digit tag ownership remains distinct from numbering hints.

## Agent research

Select **عامل پژوهش (Agent)** in chat for evidence-first, multi-step research.
The agent routes files, searches chunks, reads exact table cells and inspects
original images with the selected chat model (which must support image input).
It follows grounded document/equipment references and searches additional files
inside verified permissions and scope before streaming its final answer.

Live status and short evidence updates accompany each turn. **روند بررسی** opens
that answer's desktop side panel or mobile sheet: operations, timings, selected
files, cited chunks, asset results and incomplete steps. The operation history
is saved incrementally with the assistant message, including on stop/error,
and remains available after reload. It contains public operation summaries and
supporting evidence, not private model reasoning or provider configuration.

Research is bounded to six text passes, four asset sessions (up to eight actions
each) and 240 seconds overall. Repeated chunk searches exclude prior results;
image readings are reused for the same image and information need within a turn.
Missing, unreadable or unavailable evidence remains explicit. Router/module
switches, user library restrictions, site/equipment/train identities, source/page
grants and read-only Qdrant protection continue to apply. No migration, corpus
rebuild, ingestion worker or external service changes are needed.

## SQL Server ERP pilot

ERP mode lets the configured chat model discover SQL Server tables and views, inspect columns and
declared relationships, and generate T-SQL from the user's question. Atlas validates and runs a bounded
`SELECT` and streams an answer based on the returned rows. Standard aggregates, joins, subqueries,
and CTEs are available. The pilot has no fixed question templates or semantic catalog.

1. Use a staging database and create a dedicated SQL Server login mapped to a user in that database.
   Grant `SELECT` on the tables or views the pilot should see. Atlas discovers those objects through
   SQL Server's catalog. All signed-in users on this Atlas instance share that database access.
2. Install [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server)
   on the Atlas host and install the updated `backend/requirements.lock` into the Atlas runtime.
   Configure a chat provider that supports Chat Completions function calling.
3. Set the following in Atlas's `.env` (or `config/atlas.env` for the installed Windows service),
   then restart Atlas. Use the DNS name on the SQL Server TLS certificate. The optional
   `RAG_ERP_SQL_TRUST_SERVER_CERTIFICATE=true` setting skips certificate verification for an isolated
   local test.

   ```dotenv
   RAG_ERP_SQL_ENABLED=true
   RAG_ERP_SQL_SERVER=tcp:sql-server.example.internal,1433
   RAG_ERP_SQL_DATABASE=ERP_Staging
   RAG_ERP_SQL_USERNAME=atlas_erp_reader
   RAG_ERP_SQL_PASSWORD='replace-with-the-staging-login-password'
   ```

4. Open a new Atlas chat and ask about a record in the staging database. Plain text chats use ERP
   mode while the setting is enabled. Chats with active document attachments use the document agent.
   Disabling the setting restores the standard document chat. No Atlas schema migration is required.

The configured model provider receives the question and relevant schema and result data. Atlas uses
the SQL credentials only on the server. Validated SQL is written to the API log for pilot debugging
and can contain values supplied in the question. Chat history stores the answer and operation status.

## Studio exports

Studio is disabled by default. To enable it, set `RAG_STUDIO_ENABLED=true` in
the server's `.env` and restart the API. Reports can be requested directly in
chat while Studio is disabled.

Choose **ساخت خروجی** under the message box to generate an editable PowerPoint
or Word report, a vector infographic, or an offline interactive mind map.
Selection applies to one message. The regular chat and its RAG settings are
the default. Studio takes the current attachments, including Word documents,
and uses authorized Knowledge sources when the chat's **دانش سازمانی** control
is on. The conversation supplies the audience and instructions. Source IDs
and quoted evidence are checked before rendering, and charts use original cells
from scoped tables. Drawings are reopened only through their existing file grants.

Studio first gathers the applicable evidence and shows the proposed content in
the chat. Source labels and references stay in Studio and are omitted from
exported files. Use **درخواست اصلاح** to send changes through the chat composer.
Each revision has a new reviewable version. **تأیید و ساخت فایل** creates the
files from the version you reviewed. Source access is checked again before
the output is rendered or downloaded.

The conversation retains each job and its private files. Reloading the page
restores progress and download links. File access follows conversation ownership
and current source access. Deleting a conversation, or replacing the affected
messages by editing a turn, removes its corresponding Studio files.

Studio uses the configured chat provider. Install the updated backend lock
and apply Alembic migration `0005` as part of a server update. Generation uses
the API's on-demand job runner and runs on a separate queue from ingestion.
LibreOffice enables optional report PDF conversion and page previews. The
editable Word file is retained if conversion fails. Slide and SVG previews are
generated locally with the bundled [Vazirmatn](https://github.com/rastikerdar/vazirmatn)
font. The font license is included alongside the assets.

PowerPoint uses a cover and 13 content layouts.
The 32 bundled Lucide icons support semantic,
multicolored section and point markers; their paths remain editable in Office.
Slide text is measured before export, and a dense plan is rewritten once rather
than silently clipped. Explicit slide/page counts include the cover and are
enforced after source validation and again against the rendered slide list.
Persian, Arabic and English digits and written counts are accepted, including
`۸ صفحه`, `هشت اسلاید` and `8 pages`. Requests from 1 to 100 slides are supported;
long presentations are generated in bounded batches. Validated material can be
separated across more slides without inventing facts or duplicating content.
Studio researches broad source-backed presentations across multiple aspects
and revisits sparse areas with alternate queries. A content slide aims for
five or six verified points when enough relevant material fits.
PowerPoint searches prioritize the main aspects in parallel, then make a
targeted pass when the first results leave major gaps. If the optional model
rewrite is slow, Studio builds the draft from the verified findings it has.
Every slide, including the cover, needs at least three distinct visible items.
A title, meaningful subtitle, content point, figure, or chart can each count as
one item. Decorative icons, footers, and citations do not count. If there is
too little material to meet the minimum and the requested slide count, the
job reports an error and offers a retry.
Speaker notes retain the complete text and evidence limitations.
Cover, heading and body typography uses a restrained size hierarchy. Body prose
is exported as native justified paragraphs, including correct RTL direction;
headings and chart labels retain their natural alignment.
Slide headings are capped at 25.5 pt, ordinary body text is typically 15–18 pt,
and cover titles are about 33 pt. Covers use industrial symbols such as a factory,
maintenance tool or gauge; generic bullseyes are excluded from cover artwork.
Studio shows the template
name alongside each slide preview and identifies the template used in report,
infographic, and mind map exports.
Existing exports keep their original files; use **ساخت مجدد خروجی** to apply the
new templates to an earlier job.

## Local development

To run the application on Windows, install the locked dependencies in a root
`.venv` and copy `backend/.env.example` to `.env`. Set the Atlas PostgreSQL URL,
choose a first-run administrator password, and apply the Alembic migrations from
`backend/`. For the bundled frontend, set `RAG_SERVE_FRONTEND=true`,
`RAG_PUBLIC_URL=http://127.0.0.1:8781`, and `RAG_SECURE_COOKIES=false` in the
local configuration. Double-click `run-local.cmd` or run this from PowerShell:

```powershell
.\run-local.ps1
# Rebuild after frontend changes:
.\run-local.ps1 -Build
# Check configuration and service connections without starting the app:
.\run-local.ps1 -CheckOnly
```

The launcher uses the existing root `.env` and `.venv/Scripts/python.exe`,
checks the configured PostgreSQL and Qdrant connections, builds a missing
frontend, and starts the local API in the background at
`http://127.0.0.1:8781`. It opens the browser after `/api/health` responds;
pass `-NoBrowser` to skip opening it. Repeated runs reuse the running API.
PostgreSQL must be reachable. For vector indexing during local uploads, place
the Windows Qdrant release executable in `data/local-qdrant/bin/qdrant.exe`,
configure an embedding model, and set `RAG_QDRANT_URL=http://127.0.0.1:6345`
and `RAG_QDRANT_READ_ONLY=false` in `.env`. The launcher starts the dedicated
Qdrant instance with `local/qdrant.yaml`. Other Qdrant URLs use read-only
mode. Logs are in
`logs/local-api.out.log` and `logs/local-api.err.log`. If you enable V5
registration, check its status in the admin overview after startup.

Use Python 3.12+, Node.js 24 LTS and PostgreSQL. PostgreSQL is the application's
main database; isolated tests can explicitly use SQLite. Set its connection URL
in the checkout root's `.env`.

```sh
python -m venv .venv
.venv/bin/pip install -r backend/requirements.lock
cp backend/.env.example .env
# Set the Atlas database and bootstrap password. For local HTTP development,
# set RAG_PUBLIC_URL=http://localhost:3000 and RAG_SECURE_COOKIES=false.
cd backend
../.venv/bin/python -m alembic upgrade head
../.venv/bin/uvicorn app.main:app --port 8781
# In a second terminal, from the repository root:
cd frontend
npm ci
NEXT_PUBLIC_API_URL=http://localhost:8781 npm run dev
```

Set a unique `RAG_BOOTSTRAP_PASSWORD` before starting with an empty database. The administrator signs in with `RAG_BOOTSTRAP_USERNAME` (default `admin`).
The default administrator username and email are `admin` and `admin@atlas.local`.
Remove the bootstrap password from `.env` once the account has been created.
Authentication
uses Argon2id, opaque revocable sessions, HTTP-only cookies and CSRF validation.
Set `RAG_SECURE_COOKIES=true` and the correct HTTPS public URL in production.

## Configuration

- **اتصال مدل‌ها و مسیریابی**: independent compatible chat/routing/embedding/reranking API
  connections; endpoint, model and encrypted key. No provider is hardcoded.
- **هویت و ظاهر**: runtime app name, tagline and verified image logo.
  Normalized logo bytes are shared through the application database; legacy
  local logo files are backfilled at API startup so instances do not need a
  shared branding folder. Custom logos sit on a light glass tile for contrast.
- **کاربران و گروه‌ها**: local accounts, administrator/knowledge editor/user
  roles, account suspension, password resets and knowledge-base group access.
- **ورود سازمانی**: OIDC with state/nonce/PKCE, Entra ID or AD FS. Existing local
  accounts are not silently linked by email. SAML and direct LDAP/SCIM directory
  synchronization are not implemented in this release.
- **پایگاه‌های دانش**: metadata-scoped Markdown, text and digital PDFs; exact
  CSV tables and original image figures. Scanned PDFs require the existing OCR
  endpoint configured for the Atlas instance.
- Existing extraction bundles can be mounted outside the checkout. Configure
  their absolute path in module settings and import the catalog through the
  administrator API `/api/admin/bundle/import` with `{"kb_id":"..."}`.
  Their original registries and figure bytes remain immutable.

Qdrant is optional until an embedding connection is configured. Without it,
retrieval uses scoped PostgreSQL full-text search (a lexical fallback in SQLite).
The deployment defaults to read-only Qdrant: native uploads cannot change its
collections or points. Ingestion runs as finite tasks inside the API and stops
when queued work is finished. No model weights or worker service are installed.

## Configurable public path

Root and nested URL deployments share one canonical configuration. See
[public URL and reverse proxy setup](docs/base-path.md) for settings, rebuild
requirements, authentication paths and the manual Nginx location template.

## Native V5 integration

For optional **V5 dataset** integration, embedded asset handling and read-only
reuse of OpenWebUI's existing Qdrant vectors, follow the
[native V5 reference](docs/native-v5.md). No external Gateway URL or OpenWebUI Function
installation is required. Read the existing catalog/assets directly from
a configured Atlas data directory, map its exact tenant/file/hash identities, then register
access metadata in permission-controlled Atlas libraries. Knowledge text
stays in Qdrant; no source Markdown or Gateway-data copy is required. The API
automatically registers separate V5 Text, Tables and Figures libraries at startup
once its mapping is configured; there is no always-running worker. Existing
combined V5 libraries are split while preserving document identities and access
groups. Companion records never enter prose vector retrieval.
Configure the model endpoints, names and credentials for the Atlas instance.

Each knowledge base supports nested logical folders, folder renaming, document
moves, multiple-file uploads and browser directory uploads. Directory uploads
preserve their root and subfolder paths; browsers do not provide empty folders.
The sync upload mode compares SHA-256 content hashes and replaces changed files
at the same library/folder/filename while preserving document identity and
existing site/equipment metadata. Reselect the same local directory to resync.
Uploads retry only failed files in the current page.

Word `.docx` files and PDFs with a text layer use built-in extraction.
Install `libreoffice-writer` on Ubuntu to enable legacy Word `.doc` uploads.
To enable OCR for scanned PDFs, set `RAG_MARKER_API_URL` in the server's
`.env` to your synchronous Marker multipart endpoint. Set `RAG_MARKER_API_KEY` only if
the endpoint requires bearer authentication. Both conversions run in the
document processing queue. Atlas retains the original files for download
and preserves PDF page numbers for citations. After setting up a missing
converter, use the document's reindex action to retry a failed file.

The knowledge browser initially loads library cards and aggregate processing
counts. Select a library to load its files, 50 per page. Search runs on the server
across the selected folder and its descendants, rather than only the current page.
An explicit `RAG_QDRANT_URL` overrides a saved UI endpoint, including when using
an SSH tunnel; credentials remain encrypted and Qdrant read-only mode still applies.

Existing nontechnical OpenWebUI libraries can be registered without uploading or
copying their source files. From the project root, set `PYTHONPATH=backend` and
run `.venv/Scripts/python.exe -m app.openwebui_sources --tenant-id <company-kb-id>`
(repeat `--tenant-id` for multiple libraries). New libraries receive a restricted
access group; existing Atlas group grants survive repeated registration.
The registration checks every existing point's tenant, file, revision and
embedding model, and retains text digests for post-query revalidation. It never
infers V5 page grants for ordinary company documents.

To mirror OpenWebUI folder paths, set `RAG_OPENWEBUI_URL` and
`RAG_OPENWEBUI_API_KEY` in the ignored `.env`, then run the same module with
`--sync-folders --table-tenant <v5-table-kb-id> --figure-tenant <v5-figure-kb-id>`.
This reads paged file metadata and the read-only `/sync/diff` comparison to include
empty directories. Source content, permissions and vectors are not modified;
only the corresponding managed Atlas documents and logical folders change.

Uploads display browser-reported byte progress across the selected files, the
current filename and registered file count. Once transfer completes, the library
shows document preparation progress independently, including queued, processing
and failed documents. A failed transfer retains successfully registered files
when retrying.

For on-demand sync, administrators can connect server directories beneath
`/opt/atlas/data/sync` from the library's sync page. Place files there or mount
a network share beneath that directory and grant the `atlas` service user
read access. Arbitrary server paths and symlinks outside the source are rejected.
Checks run at API startup, on application mutations or an explicit check request,
respecting the configured minimum interval. There is no idle-time polling service.
Administrators can pause the connection or remove it. Sync retains
documents whose source files disappear. At most 2,000 supported files are handled
per source; individual upload limits also apply. Source errors appear on the
sync page. Folder trees managed by a sync connection must be disconnected before
renaming or moving their synced documents.

Application settings under **مدیریت سامانه → اتصال مدل‌ها و مسیریابی** control
word-based chunk size, overlap, minimum tail size, Top K, candidate count,
source context character budget, hybrid search and optional reranking for every
knowledge base, including personal attachments. Knowledge-base forms only manage
metadata and access. Existing application settings are retained; former KB
retrieval overrides are retired by migration 0004.

A short final tail is merged with the previous window; short source documents
are preserved. Chunk boundaries never cross exported source-document/page
boundaries. Changing chunk settings requires reprocessing existing documents
using each library's reindex action; retrieval changes take effect immediately.
Search ranks authorized sources together across the selected libraries and
applies one application-wide Top K and context budget per request.

## Deployment packages

The Windows Installer and Updater are distributed separately. They do not form
part of this source checkout. Keep the installation's data directory and
encryption key across releases so saved provider credentials remain readable.

## Verification

```sh
cd backend
../.venv/bin/python -m pytest tests -q
cd ../frontend
npm run typecheck
npm run build
npx playwright test
```

Live model and OIDC integration require a configured reachable
provider and identity server; automated tests use controlled model responses.

The browser regression suite serves the built frontend locally and mocks API
responses to verify streaming message identity and responsive navigation.
Backend tests default to isolated SQLite. Set `RAG_TEST_POSTGRES_URL` to a
disposable database whose name ends in `_integration` to exercise PostgreSQL's
real query path. The fixture destroys/recreates that database's application
tables, so never supply a production database URL.

## Asset attribution

Vazirmatn is bundled under the SIL Open Font License. The bundled Lucide icon
paths are covered by the notices in `backend/app/studio/ICONS-LICENSE.txt`.
