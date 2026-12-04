"""Read existing Qdrant text within exact catalog, tenant and file-hash scopes."""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx

from .config import settings
from .db import Chunk
from .domain.gateway.knowledge_format import source_segments
from .domain.gateway.metadata import entry_source_scopes
from .providers import embed, qdrant_uses_environment
from .ingestion import tokenize
from .v5_hashes import binding_hash_fields, metadata_hash_values


@lru_cache(maxsize=2)
def load_manifest(path, mtime, size):
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if manifest.get("version") not in (1, 2) or not isinstance(manifest.get("files"), dict):
        raise ValueError("Unsupported existing-vector manifest")
    return manifest


def configured_manifest():
    if not settings.qdrant_manifest:
        return None
    path = Path(settings.qdrant_manifest).resolve()
    stat = path.stat()
    return load_manifest(str(path), stat.st_mtime_ns, stat.st_size)


def payload_value(payload, field):
    value = payload
    for part in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def binding_for(entry, path):
    if not settings.qdrant_manifest or any(
        key in entry for key in ("figure_catalog_version", "table_catalog_version")
    ):
        return None
    manifest = configured_manifest()
    binding = manifest["files"].get(entry["catalog_id"])
    if binding is None:
        raise ValueError("Missing existing-vector mapping for a V5 prose file")
    binding = {**binding, "embedding_model": manifest["embedding_model"],
               "query_prefix": manifest.get("query_prefix", "")}
    if not isinstance(binding.get("collection"), str) or not re.fullmatch(
        r"[A-Za-z0-9_.-]{1,200}", binding["collection"]
    ):
        raise ValueError("Invalid existing collection")
    matches = binding.get("match")
    if not isinstance(matches, dict) or not 1 <= len(matches) <= 8 or any(
        not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,150}", field)
        or type(value) not in (str, int, bool) or value == ""
        for field, value in matches.items()
    ):
        raise ValueError("Supply exact existing payload identity fields")
    text_field = binding.get("text_field", "text")
    if not isinstance(text_field, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,150}", text_field):
        raise ValueError("Invalid text payload field")
    binding["text_field"] = text_field
    if binding.get("vector_name") is not None and (
        not isinstance(binding["vector_name"], str) or not binding["vector_name"]
    ):
        raise ValueError("Invalid named vector")
    if not isinstance(binding["query_prefix"], str) or not isinstance(binding["embedding_model"], str):
        raise ValueError("Invalid embedding profile")
    if manifest["version"] == 2:
        digest = entry.get("sha256", "")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Catalog must contain the original indexed file hash")
        scopes = entry_source_scopes(entry)
        if not scopes or any(
            not isinstance(scope["allowed_pages"], list) or not scope["allowed_pages"]
            or any(type(page) is not int or page < 1 for page in scope["allowed_pages"])
            for scope in scopes
        ):
            raise ValueError("Indexed sources require exact catalog source/page scopes")
        fields = binding_hash_fields(binding)
        if (not all(key in binding["match"] for key in ("tenant_id", "metadata.file_id"))
                or any(field in binding["match"] and binding["match"][field] != digest for field in fields)):
            raise ValueError("Indexed file hash does not match the catalog")
        binding["source_mode"] = "qdrant"
    else:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if binding.get("sha256") != digest or entry.get("sha256", digest) != digest:
        raise ValueError("Existing-vector mapping does not match current V5 file hash")
    return binding


def verified_chunks(document, binding, point, approved):
    payload = point.get("payload", {})
    if any(payload_value(payload, field) != value for field, value in binding["match"].items()):
        return []
    text = payload_value(payload, binding["text_field"])
    if not isinstance(text, str) or not text.strip():
        return []
    if binding.get("source_mode") == "openwebui":
        # These ordinary company documents have no V5 page/source markers.
        # Bind each observed point's exact text rather than inventing page grants.
        if approved is not None:
            return []
        digest = hashlib.sha256(text.encode()).hexdigest()
        if binding.get("point_hashes", {}).get(str(point.get("id"))) != digest:
            return []
        ident = hashlib.sha256((document.id + "|" + binding["collection"] + "|" + str(point["id"])).encode()).hexdigest()[:32]
        return [Chunk(id=ident, document_id=document.id, text=text, page=None,
                      source_document_id="", ordinal=0, search_text="")]
    if binding.get("source_mode") == "qdrant":
        observed = metadata_hash_values(payload.get("metadata", {}))
        if not any(observed.get(field) == binding["sha256"] for field in binding_hash_fields(binding)):
            return []
        entry = document.attributes["catalog_entry"]
        if entry.get("sha256") != binding["sha256"]:
            return []
        results = []
        scopes = entry_source_scopes(entry)
        if not scopes or any(not scope["allowed_pages"] for scope in scopes):
            return []
        for index, segment in enumerate(source_segments(text)):
            source_id, page = segment["document_id"], segment["source_page"]
            if approved is not None and source_id not in approved:
                continue
            if not segment["content"].strip() or not any(
                scope["document_id"] == source_id and scope["allowed_pages"] is not None
                and page in scope["allowed_pages"] for scope in scopes
            ):
                continue
            ident = hashlib.sha256((document.id + "|" + binding["collection"] + "|" + str(point["id"]) + "|" + str(index)).encode()).hexdigest()[:32]
            results.append(Chunk(id=ident, document_id=document.id, text=segment["content"],
                                 source_document_id=source_id, source_title=segment["source_document"],
                                 page=page, ordinal=0, search_text=""))
        # A clipped prefix has no exact page marker. It can be used at file level
        # only when routing permits every original source in that file. Never
        # attribute it to a guessed page or to a narrowed shared-manual scope.
        from .domain.gateway.knowledge_format import BOUNDED_CONTEXT, PAGE_HEADER, SECTION_CONTEXT
        markers = (list(BOUNDED_CONTEXT.finditer(text)) or list(PAGE_HEADER.finditer(text))
                   or list(SECTION_CONTEXT.finditer(text)))
        prefix = text[:markers[0].start()] if markers else text
        prefix = re.sub(r"^Knowledge scope:[^\n]*(?:\n|$)", "", prefix).strip()
        docs = set(entry.get("document_ids", []))
        if prefix.strip() and docs and (approved is None or docs.issubset(set(approved))):
            ident = hashlib.sha256((document.id + "|" + binding["collection"] + "|" + str(point["id"]) + "|prefix").encode()).hexdigest()[:32]
            results.insert(0, Chunk(id=ident, document_id=document.id, text=prefix,
                                   source_document_id=next(iter(docs)) if len(docs) == 1 else "",
                                   page=None, ordinal=0, search_text=""))
        return results
    # Stored OpenWebUI chunks can cross pages. Validate each existing fragment
    # independently against one local source page; never borrow the payload's page.
    parsed = list(source_segments(text))
    fragments = [(s["content"], s["document_id"], s["source_page"]) for s in parsed]
    if not parsed:
        fragments = [(text, None, None)]
    else:
        # Preserve a clipped leading page tail when its identity is uniquely provable.
        from .domain.gateway.knowledge_format import BOUNDED_CONTEXT, PAGE_HEADER, SECTION_CONTEXT
        markers = (list(BOUNDED_CONTEXT.finditer(text)) or list(PAGE_HEADER.finditer(text))
                   or list(SECTION_CONTEXT.finditer(text)))
        if markers and text[:markers[0].start()].strip():
            fragments.insert(0, (text[:markers[0].start()], None, None))
    results = []
    segments = list(source_segments(document.content))
    for index, (fragment, source_id, page) in enumerate(fragments):
        normalized = " ".join(fragment.split())
        if not normalized:
            continue
        matches = [s for s in segments
                   if (source_id is None or (s["document_id"] == source_id and s["source_page"] == page))
                   and (approved is None or s["document_id"] in approved)
                   and normalized in " ".join(s["content"].split())]
        if len(matches) != 1:
            continue
        source = matches[0]
        ident = hashlib.sha256((document.id + "|" + binding["collection"] + "|" + str(point["id"]) + "|" + str(index)).encode()).hexdigest()[:32]
        results.append(Chunk(id=ident, document_id=document.id, text=fragment,
                             source_document_id=source["document_id"], source_title=source["source_document"],
                             page=source["source_page"],
                             ordinal=0, search_text=""))
    return results


def source_passages(chunk):
    """Keep distinct source sections from diluting each other's relevance.

    Split only already verified page text, retaining exact bytes and provenance.
    Short pages and text without Markdown section boundaries stay intact.
    """
    if len(chunk.text) < 1000:
        return [chunk]
    boundaries = [0] + [m.start() for m in re.finditer(
        r"(?m)^(?:#{1,6}\s+[^\n]+|\*\*[^*\n]+\*\*)[ \t]*$", chunk.text
    ) if m.start() > 0] + [len(chunk.text)]
    if len(boundaries) <= 2:
        return [chunk]
    return [Chunk(
        id=hashlib.sha256(f"{chunk.id}|{start}".encode()).hexdigest()[:32],
        document_id=chunk.document_id, source_document_id=chunk.source_document_id, source_title=chunk.source_title,
        page=chunk.page, text=chunk.text[start:end], ordinal=chunk.ordinal, search_text="",
    ) for start, end in zip(boundaries, boundaries[1:]) if chunk.text[start:end].strip()]


def binding_filter(binding):
    must = [{"key": field, "match": {"value": value}} for field, value in binding["match"].items()]
    if binding.get("source_mode") == "qdrant":
        fields = binding_hash_fields(binding)
        if not any(field in binding["match"] for field in fields):
            must.append({"should": [{"key": field, "match": {"value": binding["sha256"]}}
                                    for field in fields]})
    return {"must": must}


async def query_existing(cfg, provider, query, documents, approved_sources, *, exclude=()):
    groups = {}
    title_phrase = None
    title_matches = set()
    current_entries = None
    if cfg.get("bundle_path"):
        from .modules.registry import store_for
        store = store_for(cfg)
        current_entries = {entry["catalog_id"]: entry for entry in store.catalog["files"]}
    for doc in documents:
        binding = doc.attributes.get("external_qdrant")
        if not binding:
            continue
        if binding["embedding_model"] != provider["model"]:
            raise ValueError("Existing Qdrant vectors require their original embedding model")
        if binding.get("source_mode") == "qdrant" and current_entries is not None:
            entry = doc.attributes.get("catalog_entry", {})
            if current_entries.get(entry.get("catalog_id")) != entry:
                raise ValueError("Catalog source changed; regenerate the mapping and refresh registration")
        # Recheck source bytes after bundle updates; stale bindings cannot authorize text.
        digest = (binding["sha256"] if binding.get("source_mode") == "openwebui" else
                  doc.attributes.get("catalog_entry", {}).get("sha256")
                  if binding.get("source_mode") == "qdrant"
                  else hashlib.sha256(Path(doc.path).read_bytes()).hexdigest())
        if digest != binding["sha256"]:
            raise ValueError("V5 source changed; refresh the existing-vector binding")
        # Give a named company procedure its own candidate pool. Its body
        # can rank below broader HR material for a short topic query.
        title_match = False
        if binding.get("source_mode") == "openwebui":
            if title_phrase is None:
                query_terms = tokenize(query)
                title_phrase = f" {' '.join(query_terms)} " if len(query_terms) >= 3 else ""
            title_match = bool(title_phrase and title_phrase in f" {' '.join(tokenize(doc.title))} ")
        if title_match:
            title_matches.add(doc.id)
        key = (binding["collection"], binding.get("vector_name"), binding["query_prefix"], title_match)
        groups.setdefault(key, []).append((doc, binding))
    hits = []
    excluded = set(exclude)
    point_keys = {}
    headers = {"api-key": cfg["qdrant_api_key"]} if cfg.get("qdrant_api_key") else {}
    limit = cfg.get("candidate_k", 48)
    async with httpx.AsyncClient(timeout=30, follow_redirects=False,
                                 trust_env=qdrant_uses_environment(cfg["qdrant_url"])) as client:
        vectors = {}
        for (collection, vector_name, prefix, _), members in groups.items():
            if prefix not in vectors:
                vectors[prefix] = (await embed(provider, [prefix + query]))[0]
            # Bound each request while retaining every authorized mapping.
            for start in range(0, len(members), 64):
                batch = members[start:start + 64]
                alternatives = [binding_filter(binding) for _, binding in batch]
                body = {"query": vectors[prefix], "filter": {"should": alternatives},
                        "limit": limit, "with_payload": True, "with_vector": False}
                if vector_name:
                    body["using"] = vector_name
                response = await client.post(
                    cfg["qdrant_url"].rstrip("/") + "/collections/" + quote(collection, safe="") + "/points/query",
                    headers=headers, json=body)
                response.raise_for_status()
                for point in response.json()["result"]["points"]:
                    owners = [(doc, binding) for doc, binding in batch
                              if all(payload_value(point.get("payload", {}), f) == v
                                     for f, v in binding["match"].items())]
                    if len(owners) == 1:
                        doc, binding = owners[0]
                        for chunk in verified_chunks(doc, binding, point, approved_sources.get(doc.id)):
                            for passage in source_passages(chunk):
                                if passage.id in excluded:
                                    continue
                                passage.retrieval_score = point.get("score")
                                passage.retrieval_score_kind = "indexed_point_similarity"
                                hits.append((point.get("score", 0), passage))
                                point_keys[passage.id] = (doc.id, collection, str(point["id"]))
    unique = {}
    terms = set(tokenize(query)) if cfg.get("hybrid") else set()
    # One indexed point can contain many source pages. Its vector score applies
    # equally to every verified fragment; break those ties by the requested
    # topic instead of filling the context with the file's opening pages.
    for score, chunk in sorted(hits, key=lambda hit: (
        hit[1].document_id not in title_matches,
        -hit[0], -len(terms.intersection(tokenize(hit[1].text))) if cfg.get("hybrid") else 0
    )):
        unique.setdefault(chunk.id, chunk)
    chunks = list(unique.values())
    if chunks:
        if cfg.get("hybrid"):
            sparse = sorted(range(len(chunks)), key=lambda i: (
                -len(terms.intersection(tokenize(chunks[i].text))), i
            ))
            fused = {i: 1 / (60 + i) for i in range(len(chunks))}
            for rank, i in enumerate(sparse):
                if terms.intersection(tokenize(chunks[i].text)):
                    fused[i] += 1 / (60 + rank)
            candidates = sorted(fused, key=lambda i: (chunks[i].document_id not in title_matches, -fused[i]))[:limit]
            chunks = [chunks[i] for i in candidates]
        else:
            # Sibling passages share their imported point's score. Take one
            # verified passage per point before returning further siblings.
            by_point = {}
            for chunk in chunks:
                by_point.setdefault(point_keys[chunk.id], []).append(chunk)
            chunks = []
            for depth in range(max(map(len, by_point.values()))):
                for passages in by_point.values():
                    if depth < len(passages):
                        chunks.append(passages[depth])
                        if len(chunks) >= limit:
                            break
                if len(chunks) >= limit:
                    break
    return chunks[:limit]
