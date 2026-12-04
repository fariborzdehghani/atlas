"""Shortlist additional files from the same authorized catalogue as the primary route."""

import asyncio
from collections import defaultdict
from urllib.parse import quote

import httpx
from sqlalchemy import case, func, literal_column, or_, select

from .db import Chunk, Document
from .domain.gateway.routing import select_entries
from .external_vectors import binding_filter
from .ingestion import tokenize, vector_collection
from .providers import ProviderError, embed, native_embedding_query, pick, qdrant_uses_environment


def lexical_file_ranks(db, ids, question, query, limit):
    terms = list(dict.fromkeys(t for t in tokenize(question + " " + query) if len(t) > 2))[:32]
    if not terms:
        return []
    if db.bind.dialect.name == "postgresql":
        language = literal_column("'simple'")
        vector = func.to_tsvector(language, Chunk.search_text)
        queries = [func.plainto_tsquery(language, term) for term in terms]
        tree = queries[0]
        for term in queries[1:]:
            tree = tree.op("||")(term)
        match = vector.op("@@")(tree)
        rank = func.ts_rank_cd(vector, tree)
    else:
        matches = [Chunk.search_text.contains(term, autoescape=True) for term in terms]
        match = or_(*matches)
        rank = sum(case((term, 1), else_=0) for term in matches)
    return list(db.scalars(select(Chunk.document_id).where(Chunk.document_id.in_(ids), match)
                           .group_by(Chunk.document_id)
                           .order_by(func.max(rank).desc(), Chunk.document_id).limit(limit)))


async def indexed_file_ranks(db, cfg, provider, ids, query, limit):
    """Fetch file IDs only. Normal passage retrieval verifies all content and page grants."""
    collection = vector_collection(provider)
    binding = Document.attributes["external_qdrant"]
    keys = ("collection", "vector_name", "query_prefix", "embedding_model", "source_mode",
            "match", "hash_fields", "sha256")
    rows = db.execute(select(Document.id, Document.attributes["vector_collection"].as_string(),
                             *(binding[k].label(k) for k in keys)).where(Document.id.in_(ids)))
    native, groups = [], defaultdict(list)
    for row in rows:
        if row[1] == collection:
            native.append(row[0])
        values = {k: row._mapping[k] for k in keys}
        if (values["source_mode"] in {"qdrant", "openwebui"} and values["embedding_model"] == provider["model"]
                and values["match"] and "metadata.file_id" in values["match"]):
            profile = (values["collection"], values["vector_name"], values["query_prefix"],
                       values["match"].get("tenant_id"))
            groups[profile].append((row[0], values))
    if not (groups or native):
        return []
    scores, vectors = {}, {}
    headers = {"api-key": cfg["qdrant_api_key"]} if cfg.get("qdrant_api_key") else {}
    async with httpx.AsyncClient(timeout=6, follow_redirects=False,
                                 trust_env=qdrant_uses_environment(cfg["qdrant_url"])) as client:
        deadline = asyncio.get_running_loop().time() + 7
        async def lookup(collection, embedding_input, vector_name, field, selector, members):
            try:
                async with asyncio.timeout_at(deadline):
                    if embedding_input not in vectors:
                        vectors[embedding_input] = (await embed(provider, [embedding_input]))[0]
                    body = {"query": vectors[embedding_input], "group_by": field, "group_size": 1, "limit": limit,
                            "filter": selector, "with_payload": False, "with_vector": False}
                    if vector_name:
                        body["using"] = vector_name
                    response = await client.post(cfg["qdrant_url"].rstrip("/") + "/collections/" +
                                                 quote(collection, safe="") + "/points/query/groups",
                                                 headers=headers, json=body)
                    response.raise_for_status()
            except (TimeoutError, httpx.HTTPError, ProviderError):
                # Another collection may already have returned authorized candidates.
                return False
            for group in response.json()["result"]["groups"]:
                for ident in members.get(group["id"], ()):
                    score = float(group["hits"][0]["score"])
                    scores[ident] = max(score, scores.get(ident, float("-inf")))
            return True

        if native:
            await lookup(collection, native_embedding_query(provider, query), None, "document_id",
                         {"must": [{"key": "document_id", "match": {"any": native}}]},
                         {ident: [ident] for ident in native})
        for (collection, name, prefix, _), documents in groups.items():
            for start in range(0, len(documents), 128):
                batch = documents[start:start + 128]
                members = defaultdict(list)
                for ident, record in batch:
                    members[record["match"]["metadata.file_id"]].append(ident)
                if not await lookup(collection, prefix + query, name, "metadata.file_id",
                                    {"should": [binding_filter(record) for _, record in batch]}, members):
                    break
    return sorted(scores, key=lambda ident: (-scores[ident], ident))[:limit]


def open_library_files(catalog, scope):
    """Candidates only. Passage reads still apply the original/page grants."""
    if (not scope.get("_library_search") or scope.get("blocked_scope") or scope.get("_named_owner")
            or "_unit_candidates" in scope or scope.get("constraints", {}).get("categories", {}).get("source") == "explicit"):
        return {}
    search_scope = {**scope, "domain": "mixed", "categories": []}
    policy = catalog.get("_routing_policy", {})
    eligible = select_entries(catalog, search_scope, routing_policy=False)
    default_site = policy.get("default_site") if policy.get("search_all_sites_when_unspecified") is False else None
    return {
        e["catalog_id"]: e for e in eligible["files"]
        if (not scope["equipment"] or e["domain"] == "technical")
        and e["catalog_id"] not in eligible["shared_manual_matches"]
        and (scope["sites"] or not e.get("sites") or e.get("document_scope") == "company-wide"
             or default_site in e["sites"] and e.get("document_scope") == "site-specific")
        and not ("figure_catalog_version" in e or "table_catalog_version" in e)
    }


async def additional_files(db, cfg, catalog, selected, question, *, query=None):
    scope = selected["decision"]
    focused = {entry["catalog_id"] for entry in selected["files"]}
    candidates = {i: e for i, e in open_library_files(catalog, scope).items() if i not in focused}
    if not candidates:
        return []
    query = query or scope["_retrieval_query"]
    limit = 12
    ranks = []
    provider = pick(cfg, "embedding_provider_id")
    if provider and cfg.get("qdrant_url"):
        try:
            ranks.append(await indexed_file_ranks(db, cfg, provider, candidates, query, limit))
        except (TimeoutError, httpx.HTTPError, ProviderError, KeyError, IndexError, ValueError):
            # The focused route remains available if a supplemental query fails.
            pass
    if cfg.get("hybrid", True):
        ranks.append(lexical_file_ranks(db, candidates, question, query, limit))
    scores = defaultdict(float)
    for ranking in ranks:
        for pos, ident in enumerate(ranking):
            scores[ident] += 1 / (60 + pos)
    return [candidates[ident] for ident in sorted(scores, key=lambda i: (-scores[i], i))[:8]]
