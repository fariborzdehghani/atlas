# Public URLs and manual reverse proxy configuration

Atlas supports `/`, `/atlas` and nested paths such as `/apps/knowledge`.
The default frontend uses the browser's origin; no hostname is compiled into it.
Other applications can keep the rest of the domain, including `/api` and `/_next`.

## Canonical configuration and builds

Keep settings in the ignored `.env` at the repository root:

```ini
RAG_PUBLIC_URL=https://example.com/apps/knowledge
RAG_BASE_PATH=/apps/knowledge
RAG_SECURE_COOKIES=true
RAG_SERVE_FRONTEND=true
# Optional consistency assertion, normally omitted:
NEXT_PUBLIC_BASE_PATH=/apps/knowledge
```

The backend derives `RAG_BASE_PATH` from `RAG_PUBLIC_URL` when omitted. The
frontend build reads the same root `.env` (process environment takes precedence),
derives Next.js `basePath`, and injects only that path into browser code.
Explicit settings must agree. Trailing slashes normalize away; `/` becomes an
empty internal prefix. Paths allow slash-separated ASCII letters, digits,
underscores, hyphens, dots and tildes (URL-unreserved characters). Empty interior segments, dot/encoded segments, public
URL credentials, queries and fragments are rejected.

For root deployment use `RAG_PUBLIC_URL=https://example.com/` and `RAG_BASE_PATH=/`.
For coexistence with OpenWebUI at `https://workspace.example.com/`, use
`RAG_PUBLIC_URL=https://workspace.example.com/atlas` and `RAG_BASE_PATH=/atlas`.
Only the `/atlas` locations belong to Atlas; retain OpenWebUI's existing
root locations. The application contains no special handling for that hostname.

Build from `frontend/` with `npm ci` then `npm run build`. Export files remain at
`frontend/out/login/index.html`, etc.; do not add a base-path directory inside
`out`. Staged builds can set `RAG_CONFIG_FILE` to the original root `.env` without
copying credentials when building outside the source directory.

Changing the base path requires rebuilding/republishing the frontend and
restarting the API with matching settings. Changing only hostname, scheme or
port requires updating `RAG_PUBLIC_URL`, restarting the API, and updating the
identity provider's redirect allowlist; no frontend rebuild is needed.
`NEXT_PUBLIC_API_URL` is an optional development-only HTTP(S) origin, without a
path, e.g. `http://localhost:8781`; changing it requires rebuilding. Omit it in
production. For subpath development this origin must also expose a proxy that
strips the configured prefix; direct unprefixed loopback API access is for root
development. The base path is appended once. Next Link/router handles navigation;
raw image, API, upload and streaming URLs use the same configured prefix.

## Exact reverse proxy contract

The API listens on **127.0.0.1:8781**. Keep it private. The proxy **strips exactly
one application prefix** from all frontend and API requests:

| Browser request | Upstream request |
| --- | --- |
| `/apps/knowledge/` | `/` |
| `/apps/knowledge/login/` | `/login/` |
| `/apps/knowledge/api/auth/login` | `/api/auth/login` |
| `/apps/knowledge/_next/static/...` | `/_next/static/...` |
| `/apps/knowledge/atlas-sign-in-petrochemical.webp` | `/atlas-sign-in-petrochemical.webp` |

Internal routes remain `/api/...`. With `RAG_SERVE_FRONTEND=true`, the same API
serves the export, including navigation data, CSS, fonts and images. The proxy
must not preserve the prefix, add another API prefix, or rewrite Location or
cookie paths. Do not also set Uvicorn `--root-path`: application middleware
restores the public ASGI path from configuration. It ignores forwarded prefix
and host headers for public URL construction. Redirects use the configured
scheme, hostname, port and path, regardless of untrusted request Host values.

Copy the location template from the separate deployment bundle into an
existing HTTPS server block after replacing every `__BASE_PATH__` with the
chosen prefix, without a trailing slash. This is a literal manual placeholder,
not an Nginx environment variable. For root, omit the exact-prefix block and use
`location /` for the proxy block; keep the trailing slash on `proxy_pass`.
This template does not install a virtual host, certificate or service. The older
`nginx.conf` from the separate deployment bundle is a complete root-only example; do not use it to replace
an existing shared-domain server block.

The bare-prefix location returns 308 to `<base>/`, preserving the query string.
Static directory and API slash redirects use 307 and retain the public prefix;
307 preserves the method/body. Browser API URLs are slashless unless declared
otherwise. `proxy_redirect off` avoids adding the prefix a second time.

SSE chat requires HTTP/1.1, buffering/cache/compression disabled and long read/send
timeouts, as shown in the template. There are **no WebSocket endpoints** in this
version; chat uses fetch/SSE. For future WebSocket endpoints, add an `http`-scope
map from `$http_upgrade` to a Connection value (`upgrade` when nonempty, `close`
otherwise), then forward `Upgrade: $http_upgrade` and the mapped Connection
value in the location. SSE does not need Upgrade headers.

Use Uvicorn `--host 127.0.0.1 --port 8781 --proxy-headers
--forwarded-allow-ips=127.0.0.1`; the existing service already does. Trust only
actual proxy addresses, never `*` on an exposed listener. The template assumes
one edge and overwrites incoming forwarding headers. Configure multiple trusted
proxy hops deliberately. Forwarded IPs support rate limiting; configured public
URLs control redirects. Keep the existing `MemoryMax=2G`. Database, model,
Qdrant, V5 mapping and Gateway settings do not change.

## Authentication

Native session and signed OIDC state cookies are host-only, HttpOnly,
SameSite=Lax, scoped to `<base>/` (or `/` at root), and Secure when configured.
Logout expires the same scoped cookie. CSRF checks are unchanged. Origin checks
compare normalized scheme, hostname and effective port, never the app path;
Origin values containing a path are rejected. Development localhost origins
remain allowed only with insecure cookies. CORS has no wildcard.

At Authentik or another OIDC provider, allow exactly
`${RAG_PUBLIC_URL}/api/auth/sso/callback`. State/nonce/PKCE checks remain in place;
success and error redirects remain inside the application path. Password changes
and administrator resets remain API operations. There is no email reset-link
flow or refresh-token cookie; sessions use the existing revocable cookie and
expiry policy.

When moving an existing root installation into a subpath, revoke old sessions
and manually clear old root-scoped Atlas cookies in the browser. The app does
not expire another path's cookies. Cookie paths prevent accidental interference,
but same-origin scripts are not isolated; untrusted apps need separate origins.

## Verification

Backend tests cover root/single/nested settings, stripped requests, cookie paths,
CSRF/logout, origins, OIDC URLs, static redirects and SSE. Existing tests cover
permissions, V5 identities, both hash fields and read-only Qdrant behavior. Use
the isolated test commands in the [README](../README.md).

For each base path, set matching `RAG_PUBLIC_URL`, `RAG_BASE_PATH` and
`NEXT_PUBLIC_BASE_PATH`, run `npm run build` and `npx playwright test` from
`frontend/`. Also run `npm run typecheck` and
`node --test tests/base-path.test.mjs`. Browser tests use real exports and mock
APIs for navigation, static resources, uploads and streaming chat. Real Nginx/TLS
and identity-provider exchanges require manual environment validation; tests do
not configure any server.

The path model follows [Next.js basePath](https://nextjs.org/docs/app/api-reference/config/next-config-js/basePath)
and [FastAPI's stripped-proxy contract](https://fastapi.tiangolo.com/advanced/behind-a-proxy/).
