"""Read-only OpenAPI tools over document-scoped CSV tables and cropped figures."""
from __future__ import annotations

import argparse
from contextlib import closing
from collections import Counter
import base64
from .figure_embed import resize_figure_embed
import csv
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import parse_qs, unquote, urlsplit
from .routing import extract_tags
from .figure_context import figure_context, figure_parts

try:
    from .common import ROOT, contained, read_json, write_json, now, gateway_auth
    from .asset_aliases import AliasCache
except ImportError:
    from common import ROOT, contained, read_json, write_json, now, gateway_auth
    from asset_aliases import AliasCache

ID = re.compile(r"^(?:tbl|fig)_[0-9a-f]{24}_p\d{4,}_[0-9a-f]{16}$")


def table_search_text(asset):
    """Search original table strings in existing immutable registry snapshots."""
    table = asset.get('table') or {}
    strings = list(table.get('headers', []))
    strings.extend(cell for row in table.get('rows', []) for cell in row)
    return '\n'.join(value for value in strings if isinstance(value,str)).casefold()


def figure_search_text(asset):
    meta = asset.get("figure_metadata") or {}
    return " ".join([
        str(asset.get("caption") or ""), str(asset.get("title") or ""), str(asset.get("section") or ""),
        figure_context(asset)["observed_labels"],
        *map(str, meta.get("tag_families") or []),
        *map(str, meta.get("visible_tags") or []),
    ]).casefold()


def _figure_signals(meta):
    return sorted({str(tag).upper() for tag in meta.get("visible_tags") or [] if "_" in str(tag)})[:24]


def _link_figures(results):
    parts = figure_parts(results)
    references = {item["canonical_id"]: item["asset_id"] for item in results}
    seeds = sorted(results, key=lambda item: (-item["score"], item["asset_id"]))[:3]
    for item in results:
        item["figure_parts"] = [
            {"reference": references[part["asset_id"]], "role": part["role"]}
            for part in parts.get(item["canonical_id"], [])
        ]
        linked = []
        for seed in seeds:
            if seed is item or any(seed[key] != item[key] for key in ("package_id", "document_id", "equipment")):
                continue
            signals = sorted(set(item["observed_signals"]) & set(seed["observed_signals"]))
            if signals:
                linked.append({"reference": seed["asset_id"], "shared_signals": signals[:4]})
        item["linked_figures"] = linked
        if linked:
            item["score"] += 1


def _figure_neighbors(db, matches):
    """Recover the unscored half of a chart from the same authorized page."""
    pages = {(asset["document_id"], asset["source_page"])
             for asset, _ in matches if asset.get("bbox") and asset.get("page_bbox")}
    if not pages:
        return []
    clauses = " OR ".join("(document_id=? AND source_page=?)" for _ in pages)
    params = [value for pair in sorted(pages) for value in pair]
    rows = list(db.execute(
        "SELECT payload FROM assets WHERE kind='figure' AND asset_allowed(payload) AND ("
        + clauses + ") LIMIT 257", params,
    ))
    if len(rows) > 256:
        return []
    neighbors = {asset["asset_id"]: asset for (payload,) in rows if (asset := json.loads(payload))}
    parts = figure_parts(neighbors.values())
    scores = {}
    matched = {asset["asset_id"] for asset, _ in matches}
    for asset, score in matches:
        for part in parts.get(asset["asset_id"], []):
            ident = part["asset_id"]
            if ident not in matched:
                scores[ident] = max(scores.get(ident, 0), score)
    return [(neighbors[ident], score) for ident, score in scores.items()]


class AssetStore:
    def __init__(self, packages_root, output_name="rag_v2"):
        self.root = Path(packages_root).resolve()
        self.output_name = output_name
        self._alias_cache = AliasCache()

    def alias_index(self):
        paths = [self.root/'asset-aliases.json', self.root.parent/'asset-aliases.json']
        paths.extend(output/'registry/asset-aliases.json' for output, _ in self.registries())
        return self._alias_cache.get(paths)

    def reference(self, canonical):
        return self.alias_index().reference(canonical)

    def follow_figure_signals(self, origins, *, asset_allowed, exclude=(), registry_scope=None,
                              preferred_signals=()):
        """Find exact signal matches in other authorized pages of the same original."""
        by_document = {}
        excluded = set(exclude)
        for asset, terminals in origins:
            key = (asset.get("package_id"), asset.get("equipment"), asset.get("document_id"))
            if not all(key):
                continue
            excluded.add(asset["asset_id"])
            signals = (asset.get("figure_metadata") or {}).get("visible_tags") or ()
            by_document.setdefault(key, set()).update(
                tag.upper() for tag in signals
                if isinstance(tag, str) and tag.upper() in terminals
            )
        documents = sorted({key[2] for key, signals in by_document.items() if signals})
        if not documents:
            return []
        aliases = self.alias_index()
        hits, frequencies = [], Counter()
        placeholders = ",".join("?" for _ in documents)
        for output, path in self.registries():
            registries = {output.parent.name, output.parent.parent.name + "/" + output.parent.name}
            if registry_scope is not None and not registries.intersection(registry_scope):
                continue
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                for (payload,) in db.execute(
                    f"SELECT payload FROM assets WHERE kind='figure' AND document_id IN ({placeholders})",
                    documents,
                ):
                    asset = json.loads(payload)
                    key = (asset.get("package_id"), asset.get("equipment"), asset.get("document_id"))
                    tags = (asset.get("figure_metadata") or {}).get("visible_tags") or ()
                    shared = by_document.get(key, set()).intersection(str(tag).upper() for tag in tags)
                    reference = aliases.reference(asset["asset_id"])
                    if (not shared or asset["asset_id"] in excluded or reference in excluded
                            or not asset_allowed(asset)):
                        continue
                    frequencies.update((key, tag) for tag in shared)
                    hits.append((asset, key, shared))
        # Rare exact signals and explicit stop labels make useful leads, not proof of a connection.
        def stop_labels(asset):
            return len(re.findall(r"(?im)^\s*STOP\b", figure_context(asset)["observed_labels"]))

        def priority(hit):
            asset, key, shared = hit
            return (not shared.intersection(preferred_signals), -stop_labels(asset),
                    -sum(1 / frequencies[key, tag] for tag in shared), asset["asset_id"])

        ranked = sorted(hits, key=priority)
        return [
            {"reference": aliases.reference(asset["asset_id"]), "signals": sorted(shared)[:8],
             "title": asset.get("caption") or asset.get("title"), "source_page": asset.get("source_page"),
             "command_candidate": bool(stop_labels(asset))}
            for asset, _, shared in ranked[:2]
        ]

    def registries(self):
        for package in sorted(self.root.iterdir()):
            if not package.is_dir():
                continue
            output = contained(package,self.output_name)
            path = output/"registry/assets.sqlite3"
            if path.is_file():
                yield output,path

    def lookup(self, asset_id, kind=None):
        asset_id = self.alias_index().resolve(asset_id, kind)
        found = []
        for output,path in self.registries():
            # Exported registries are immutable snapshots. Avoid creating WAL/SHM
            # sidecars when serving a read-only Linux data directory.
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                row = db.execute("SELECT payload FROM assets WHERE asset_id=?",(asset_id,)).fetchone()
            if row:
                asset = json.loads(row[0])
                if kind and asset["kind"] != kind:
                    raise KeyError("Asset is not the requested kind")
                file = contained(output,asset["file_path"])
                if not file.is_file():
                    raise FileNotFoundError("Asset file is missing")
                found.append((asset,file))
        if not found:
            raise KeyError("Unknown asset ID; no same-label fallback is performed")
        if len(found) != 1:
            raise ValueError("Duplicate asset ownership; registry repair required")
        return found[0]

    @staticmethod
    def search_tokens(query):
        return list(dict.fromkeys([*re.findall(r"[\w]+(?:[-.][\w]+)*", query.casefold()),
                                   *(tag.casefold() for tag in extract_tags(query))]))[:20]

    def table_inventory(self, *, document_id, document_scope, asset_allowed):
        return self.search("", kind="table", document_id=document_id, limit=256,
                           _document_scope=document_scope, _asset_allowed=asset_allowed,
                           _inventory=True)

    def search(self, query, *, kind=None, document_id=None, equipment=None, package_id=None, limit=10,
               _owner_scope=None, _document_scope=None, _registry_scope=None, _asset_allowed=None,
               _inventory=False, _near_page=None):
        if kind and kind not in {"table","figure"}:
            raise ValueError("kind must be table or figure")
        if not 1 <= limit <= (256 if _inventory else 50) or len(query) > 1000:
            raise ValueError("Invalid search limit or query length")
        if _inventory and (kind != "table" or not _document_scope or _asset_allowed is None):
            raise ValueError("Table inventory requires an exact source scope")

        def rank(asset, score):
            page = asset.get("source_page")
            distance, preceding = 0, False
            if _near_page is not None:
                if type(page) is int:
                    distance, preceding = abs(page - _near_page), page < _near_page
                else:
                    distance = math.inf
            return -score, distance, preceding, asset["asset_id"]

        tokens = self.search_tokens(query)
        weights = {}
        if kind == "figure":
            tags = [tag.casefold() for tag in extract_tags(query)]
            weights = {tag: 4 for tag in tags}
            if tags:
                weights[tags[0]] = 7
                if "trip" in tokens and re.fullmatch(r"[a-z]{1,5}-\d{3,6}", tags[0]):
                    signal = tags[0].replace("-", "") + "_trip"
                    tokens = list(dict.fromkeys([*tokens, signal]))
                    weights[signal] = 10
            tokens = [token for token in tokens if token not in {
                "for", "the", "and", "when", "what", "which", "conditions", "diagram", "show", "figure",
            }]
        results = []
        total_matches = 0
        aliases = None
        for output,path in self.registries():
            registry_names={output.parent.name,output.parent.parent.name+'/'+output.parent.name}
            if _registry_scope is not None and not registry_names.intersection(_registry_scope):
                continue
            clauses,params = [],[]
            if _document_scope is not None:
                if not _document_scope:
                    continue
                clauses.append("document_id IN ("+",".join("?" for _ in _document_scope)+")")
                params.extend(sorted(_document_scope))
            if _owner_scope is not None:
                if not _owner_scope:
                    continue
                clauses.append("("+" OR ".join("(package_id=? AND equipment=?)" for _ in _owner_scope)+")")
                params.extend(v for pair in sorted(_owner_scope) for v in pair)
            for key,value in [("kind",kind),("document_id",document_id),("equipment",equipment),("package_id",package_id)]:
                if value:
                    clauses.append(f"{key}=?")
                    params.append(value)
            where = " WHERE "+" AND ".join(clauses) if clauses else ""
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                matches = []
                for payload, stored_text in db.execute("SELECT payload, search_text FROM assets" + where, params):
                    asset = json.loads(payload)
                    score = 0
                    if tokens:
                        is_figure = asset["kind"] == "figure"
                        extra = figure_search_text(asset) if is_figure else table_search_text(asset)
                        searchable = (stored_text or "") + "\n" + extra
                        score = sum(weights.get(token, 1) for token in tokens if token in searchable)
                        if not score:
                            continue
                        if is_figure:
                            heading = f"{asset.get('title') or ''} {asset.get('caption') or ''}".casefold()
                            score += 2 * sum(token in heading for token in tokens)
                    if _asset_allowed is None or _asset_allowed(asset):
                        matches.append((asset, score))
                total_matches += len(matches)
                matches.sort(key=lambda match: rank(*match))
                matches = matches[:limit]
                if kind == "figure" and _asset_allowed is not None and tokens:
                    db.create_function('asset_allowed', 1, lambda payload: _asset_allowed(json.loads(payload)))
                    neighbors = _figure_neighbors(db, matches)
                    matches.extend(neighbors)
                    total_matches += len(neighbors)
                if matches and aliases is None:
                    aliases = self.alias_index()
                for asset, score in matches:
                    if not contained(output,asset["file_path"]).exists():
                        continue
                    result = {k:asset.get(k) for k in ["asset_id","kind","document_id","package_id","package_name",
                                                     "equipment","source_pdf","source_document","source_page",
                                                     "label","title","description","quality_flags"]}
                    result["score"] = score
                    if _inventory:
                        table = asset.get("table") or {}
                        result.update(headers=table.get("headers", []),
                                      fields=asset.get("fields", []),
                                      source_context=str(asset.get("context") or "")[:800])
                    if asset["kind"] == "figure":
                        meta = asset.get("figure_metadata") or {}
                        result.update(figure_context(asset), caption=asset.get("caption"),
                                      canonical_id=asset["asset_id"],
                                      observed_signals=_figure_signals(meta))
                    result['asset_id'] = aliases.reference(asset['asset_id'])
                    result['description'] = aliases.replace(result.get('description') or '')
                    results.append(result)
        if kind == "figure":
            _link_figures(results)
        results.sort(key=lambda r: rank(r, r["score"]))
        return dict(results=results[:limit],total_matches=total_matches,
                    searchable_fields=['asset_metadata','table_headers','table_cells'],
                    selection_required=total_matches>1,
                    note="Use the returned F:/T: reference or a legacy full asset ID. Verify its document; printed labels are not global references.")

    def table(self, table_id, *, offset=0, limit=100, contains=None, columns=None):
        if offset < 0 or not 1 <= limit <= 500:
            raise ValueError("offset must be nonnegative; limit must be 1..500")
        asset,path = self.lookup(table_id,"table")
        with path.open(encoding="utf-8",newline="") as stream:
            rows = list(csv.reader(stream))
        if not rows:
            raise ValueError("Empty CSV file")
        headers,rows = rows[0],rows[1:]
        data = asset["table"]
        if headers != data["headers"] or rows != data["rows"]:
            raise ValueError("CSV content differs from its extraction registry")
        indexes = list(range(len(headers)))
        if columns:
            requested = [int(v.strip()) for v in columns.split(",")]
            if len(set(requested)) != len(requested) or any(v<0 or v>=len(headers) for v in requested):
                raise ValueError("columns must be unique zero-based column indexes")
            indexes = requested
        selected = [row for row in rows if not contains or contains.casefold() in " ".join(row).casefold()]
        subset = [[row[i] for i in indexes] for row in selected[offset:offset+limit]]
        source = {k:asset[k] for k in ["document_id","package_id","package_name","equipment","source_pdf","source_page","source_sha256"]}
        selected_headers = [headers[i] for i in indexes]
        def cell(value):
            return value.replace("\\","\\\\").replace("|","\\|").replace("\n","<br>")
        markdown = "\n".join(["| "+" | ".join(map(cell,selected_headers))+" |",
                               "| "+" | ".join("---" for _ in indexes)+" |",
                               *["| "+" | ".join(map(cell,row))+" |" for row in subset]])
        return dict(table_id=table_id,title=asset["title"],label=asset["label"],source=source,
                    headers=selected_headers,header_hierarchy=[data["header_hierarchy"][i] for i in indexes],
                    rows=subset,markdown=markdown,quality_flags=asset["quality_flags"],
                    source_context=asset["context"],notes=asset.get("notes",[]),
                    total_rows=len(rows),matching_rows=len(selected),offset=offset,returned_rows=len(subset),
                    complete=(offset==0 and len(subset)==len(selected)),
                    next_offset=offset+len(subset) if offset+len(subset)<len(selected) else None)

    def figure(self, figure_id):
        asset,path = self.lookup(figure_id,"figure")
        if path.stat().st_size > 25*1024*1024:
            raise ValueError("Figure is too large for inline display")
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        caption = html.escape(asset.get("caption") or asset.get("title") or "Technical figure")
        identifier = html.escape(figure_id)
        document = html.escape(str(asset['source_document']), quote=True)
        page = html.escape(str(asset['source_page']), quote=True)
        return resize_figure_embed("<!doctype html><html><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<style>body{font:15px system-ui,sans-serif;margin:16px;color:#17212b;background:white}"
                "img{display:block;max-width:100%;height:auto}</style></head><body>"
                f"<figure data-figure-id='{identifier}' data-source-document='{document}' data-source-page='{page}'>"
                f"<img alt='{caption}' src='data:image/png;base64,{data}'></figure>"
                "</body></html>")


def openapi(require_api_key=False):
    string = lambda description:dict(type="string",description=description)
    def parameter(name,schema,required=False,where="query"):
        return dict(name=name,in_=where,required=required,schema=schema)
    def param(name,schema,required=False,where="query"):
        value = parameter(name,schema,required,where)
        value["in"] = value.pop("in_")
        return value
    def operation(name,description,parameters,content_type="application/json"):
        return dict(operationId=name,summary=description,description=description,parameters=parameters,
                    responses={"200":dict(description="Asset result",content={content_type:dict(schema={"type":"object"} if content_type=="application/json" else {"type":"string"})})})
    return dict(openapi="3.0.3",info=dict(title="Technical document assets",version="1.1.0",
                description="Fetch exact document-scoped tables and display source figures. Never substitute an asset from another document."),
                security=[dict(bearerAuth=[])] if require_api_key else [],
                components=dict(securitySchemes=dict(bearerAuth=dict(type="http",scheme="bearer")) if require_api_key else {}),
                paths={
                    "/assets/search":dict(get=operation("search_assets","Find technical table/figure IDs by metadata, table headers and original table cells. Verify document ownership before choosing a result.",[
                        param("query",string("Equipment, technical field, caption, or topic."),True),
                        param("kind",dict(type="string",enum=["table","figure"])),
                        param("document_id",string("Exact document ID when known.")),
                        param("equipment",string("Exact equipment folder identity; returned by search results.")),
                        param("package_id",string("Exact package ID when known.")),
                        param("limit",dict(type="integer",minimum=1,maximum=50,default=10))])),
                    "/tables/{table_id}":dict(get=operation("get_table","Read table values, units, headers, and source using the complete table_id from the document. Fetch further pages while next_offset is present.",[
                        param("table_id",string("Exact T:00001 reference or legacy full tbl_ ID. A printed label such as 3-1 is insufficient."),True,"path"),
                        param("offset",dict(type="integer",minimum=0,default=0)),
                        param("limit",dict(type="integer",minimum=1,maximum=500,default=100)),
                        param("contains",string("Optional literal text filter over complete rows.")),
                        param("columns",string("Optional comma-separated zero-based column indexes; omit to return all columns."))])),
                    "/figures/{figure_id}/show":dict(get=operation("show_figure","Display the source figure to the user with caption and source. The user reads graphical values; do not guess them.",[
                        param("figure_id",string("Exact F:00001 reference or legacy full fig_ ID. A printed label such as 3-1 is insufficient."),True,"path")],"text/html"))})


def make_handler(store, token=None, allowed_origins=(), *, require_api_key=False):
    if require_api_key and not token:
        raise ValueError('An API key is required when require_api_key=true')
    class Handler(BaseHTTPRequestHandler):
        def authorized(self):
            return not require_api_key or hmac.compare_digest(
                self.headers.get('Authorization','').encode('utf-8'), ('Bearer '+token).encode('utf-8'))

        def log_message(self, format, *args):
            # No URLs or query values in logs; no credential-bearing headers.
            sys.stdout.write(f"{now()} {self.command} {getattr(self,'result_status',0)}\n")
            sys.stdout.flush()

        def send(self, status, body, content_type="application/json", inline=False):
            if isinstance(body,(dict,list)):
                body = json.dumps(body,ensure_ascii=False).encode("utf-8")
            elif isinstance(body,str):
                body = body.encode("utf-8")
            self.result_status = status
            self.send_response(status)
            self.send_header("Content-Type",content_type+"; charset=utf-8" if content_type.startswith(("text/","application/json")) else content_type)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            origin = self.headers.get("Origin")
            if origin in allowed_origins:
                self.send_header("Access-Control-Allow-Origin",origin)
                self.send_header("Vary","Origin")
                self.send_header("Access-Control-Expose-Headers","Content-Type, Content-Disposition")
            if inline:
                self.send_header("Content-Disposition","inline")
                self.send_header("Content-Security-Policy","default-src 'none'; img-src data:; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            origin = self.headers.get("Origin")
            if origin not in allowed_origins:
                return self.send(403,dict(error="Origin is not configured"))
            self.result_status = 204
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin",origin)
            self.send_header("Access-Control-Allow-Methods","GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers","Authorization, Content-Type")
            self.send_header("Content-Length","0")
            self.end_headers()

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/health":
                return self.send(200,dict(status="ok",service="technical-assets",require_api_key=require_api_key,registries=sum(1 for _ in store.registries())))
            if not self.authorized():
                return self.send(401,dict(error="Bearer authentication required"))
            if parsed.path in {"/openapi.json","/"}:
                    return self.send(200,openapi(require_api_key))
            params = parse_qs(parsed.query,keep_blank_values=True)
            if any(len(values)!=1 for values in params.values()):
                return self.send(400,dict(error="Repeated query parameters are not supported"))
            args = {k:v[0] for k,v in params.items() if v[0]!=""}
            try:
                if parsed.path == "/assets/search":
                    if "limit" in args:
                        args["limit"] = int(args["limit"])
                    return self.send(200,store.search(**args))
                match = re.fullmatch(r"/tables/([^/]+)",parsed.path)
                if match:
                    for key in ["offset","limit"]:
                        if key in args:
                            args[key] = int(args[key])
                    return self.send(200,store.table(unquote(match[1]),**args))
                match = re.fullmatch(r"/figures/([^/]+)/show",parsed.path)
                if match:
                    if args:
                        raise ValueError("Figure display takes no query parameters")
                    return self.send(200,store.figure(unquote(match[1])),"text/html",inline=True)
                match = re.fullmatch(r"/figures/([^/]+)/image",parsed.path)
                if match:
                    _,path = store.lookup(unquote(match[1]),"figure")
                    return self.send(200,path.read_bytes(),"image/png")
                match = re.fullmatch(r"/tables/([^/]+)/csv",parsed.path)
                if match:
                    _,path = store.lookup(unquote(match[1]),"table")
                    return self.send(200,path.read_bytes(),"text/csv")
                return self.send(404,dict(error="Unknown endpoint"))
            except KeyError as exc:
                return self.send(404,dict(error=str(exc).strip("'")))
            except FileNotFoundError as exc:
                return self.send(409,dict(error=str(exc)))
            except (ValueError,TypeError) as exc:
                return self.send(400,dict(error=str(exc)))
            except Exception:
                return self.send(500,dict(error="Asset service could not complete this request"))
    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",type=Path,default=ROOT/"asset-api-settings.json")
    parser.add_argument("--host")
    parser.add_argument("--port",type=int)
    args = parser.parse_args(argv)
    config = read_json(args.config)
    root = args.config.resolve().parent
    state_root = contained(root,config.get("state_folder",".asset-api"))
    state_root.mkdir(exist_ok=True)
    token_path = state_root/"token.txt"
    required, token = gateway_auth(config, state_root, 'TECHNICAL_ASSET_API_KEY')
    store = AssetStore(contained(root,config.get("packages_folder","packages")),config.get("output_name","rag_v2"))
    host = args.host or config.get("host","127.0.0.1")
    port = args.port or config.get("port",8765)
    server = ThreadingHTTPServer((host,port),make_handler(store,token,config.get("allowed_origins",[]),require_api_key=required))
    server.daemon_threads = True
    server.timeout = 1
    stop = state_root/"STOP"
    stop.unlink(missing_ok=True)
    state = dict(status="RUNNING",pid=os.getpid(),host=host,port=port,started_at=now(),require_api_key=required,
                 token_file=str(token_path) if required else None)
    write_json(state_root/"status.json",state)
    print(json.dumps({k:v for k,v in state.items() if k!="token_file"}),flush=True)
    try:
        while not stop.exists():
            server.handle_request()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.update(status="STOPPED",pid=None,finished_at=now())
        write_json(state_root/"status.json",state)
        stop.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
