# Native Technical Knowledge RAG v5

This application ports the routing and on-demand source-asset workflow from
Fariborz's **Technical Knowledge RAG 5.0.0-alpha.3**.
The installed native modules identify themselves as `5.0.0-native.1`.

## Behavior

- The selected routing model (or selected chat model) classifies intent and
  whether source-asset work is needed in one call. It never chooses retrieval
  settings or generates an extra retrieval query. Invalid/unavailable routing
  produces an unresolved scope rather than falling back to keyword routing.
- Only actual user statements establish equipment and plant identity. Explicit
  new equipment, topic changes and category-wide requests reset stale scope.
  Verified context is cached for 15 minutes, capped at 256 entries, and separated
  by user, chat, model, ordered user-message history and readable metadata.
  Permission and metadata changes invalidate cached context.
- Nontechnical retrieval searches all authorized nontechnical documents using
  content relevance; filenames, subjects and equipment labels do not narrow
  that corpus. Explicit plant applicability still applies, including company-wide
  documents and excluding unknown applicability for plant-specific queries.
- Authorized technical files and original source-document IDs are filtered
  before SQL/vector retrieval. Equipment suffixes such as `A/B-ST` and
  `A-ST / B-ST` retain the correct identities. Related and numbering-family
  candidates remain explicitly unverified; they cannot establish an exact value.
- Chunking, candidate counts, Top K, context budget, hybrid search, embeddings
  and reranking remain application-wide. PostgreSQL full-text ranking and
  Qdrant provide retrieval. The separate custom BM25 corpus/index is removed;
  SQLite development uses a small lexical fallback.
- Ordinary text questions skip asset planning, even if the source happens to
  mention tables or figures. Asset requests get up to eight bounded capability
  steps. Failed or repeated actions must be corrected or clarified.
- Table values require inspected rows and exact columns. Unique quoted cells
  are verified through the same source-reading path, with original strings,
  units, notes and quality flags preserved. A component-specific row cannot
  silently borrow a neighboring component's values.
- Figures require a separate semantic relevance check, match source/page
  qualifiers and are committed as one ordered set. Original authenticated image
  files are delivered by this app; OpenWebUI iframe hooks are unnecessary.
- Previous asset references are reauthorized against the current selected
  documents on every use. Incomplete searches cannot authorize new references.

## Host adaptation

Current extraction-bundle V5 support is documented in [Ubuntu V5 setup](ubuntu-v5.md).
The vendored parser understands bounded `Source: ... | page ... | doc_...`
markers; both figure and table companion sources are permission-only and never
enter text retrieval. Read-only existing-vector reuse uses explicit tenant/file/hash
mappings and catalog source/page scopes. It reads Knowledge from Qdrant without
local corpus files; the Gateway catalog and assets are read in place. This
retains the native orchestrator below rather than executing OpenWebUI hooks.

OpenWebUI's `inlet`/`request` hooks, Knowledge discovery, model registry, tool
suppression and HTML figure delivery are replaced by this app's native
`chat`, authorization, configured providers, retrieval and image endpoints.
Nontechnical document domain metadata already identifies the relevant corpus,
so separate OpenWebUI Knowledge IDs are unnecessary. No OpenWebUI dependency or
second retrieval configuration is introduced.

The known alpha regressions in nontechnical plant isolation, consolidated-file
source isolation and equipment suffix parsing are addressed by the native
adaptation. Its existing authorization checks support administrators and ordinary
users without depending on OpenWebUI Knowledge API methods.

## Verification

`backend/tests/test_v5_native.py` covers semantic routing failures, nontechnical
corpus selection, plant and original-manual isolation, revoked access, cache
invalidation, long Persian follow-ups, table inspection/exact-cell proof,
on-demand planning, ordered figures and incomplete searches. Existing routing,
asset-registry, global-settings and browser regression suites also apply.
