"""Derived source-tag index over immutable exports; no ownership reassignment."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from .routing import extract_tags
from .knowledge_format import source_segments

VERSION=1


def source_tags(text):
    segments=list(source_segments(text))
    bodies=[]
    for segment in segments:
        body=segment['content']
        if segment.get('format_version')=='2.0.0':
            lines=body.splitlines()
            if lines and lines[0].startswith('### '):
                suffix=' — '+segment['equipment']
                if lines[0].endswith(suffix):
                    lines[0]=lines[0][:-len(suffix)]
            body='\n'.join(lines)
        bodies.append(body)
    body='\n'.join(bodies) if segments else str(text)
    body=re.sub(r'^Knowledge scope:.*$', '',body,flags=re.M)
    return set(extract_tags(body))


def enrich_catalog_tags(catalog, registries, assets_root, cache_dir=None):
    registries=list(registries)
    identity=dict(version=VERSION,registries=[(str(p),p.stat().st_size,p.stat().st_mtime_ns) for _,p in registries],
                  entries=[{k:e.get(k) for k in ['catalog_id','package_id','asset_package','source_equipment','document_ids']}
                           for e in catalog['files']])
    signature=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    cache=Path(cache_dir)/'document-tag-index.json' if cache_dir is not None else None
    index=None
    if cache and cache.is_file():
        try:
            saved=json.loads(cache.read_text(encoding='utf-8'))
            if saved.get('signature')==signature:
                index=saved['mentions']
        except (ValueError,KeyError,OSError):
            pass
    cache_hit=index is not None
    if index is None:
        owners={}
        for entry in catalog['files']:
            if entry['domain']!='technical':continue
            for owner in entry.get('source_equipment',[]):
                owners.setdefault((entry['package_id'],owner),[]).append(entry)
        index={}
        for output,path in registries:
            try:registry_name=output.parent.relative_to(assets_root).as_posix()
            except ValueError:registry_name=output.parent.name
            def record(payload,table=False):
                data=json.loads(payload)
                document=data['document_id']
                entries=[e for e in owners.get((data.get('package_id'),data.get('equipment')),[])
                         if document in e.get('document_ids',[]) and
                         (not e.get('asset_package') or e['asset_package']==registry_name)]
                if not entries:return
                if table:
                    cells=data.get('table') or {}
                    text='\n'.join([*cells.get('headers',[]),
                                    *(cell for row in cells.get('rows',[]) for cell in row)])
                    tags=set(extract_tags(text))
                else:
                    tags=set()
                    for page in data.get('pages',[]):
                        tags.update(source_tags(page.get('text','')))
                if tags:
                    for e in entries:
                        index.setdefault(e['catalog_id'],{}).setdefault(document,set()).update(tags)
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                if 'payload' in {row[1] for row in db.execute('PRAGMA table_info(documents)')}:
                    for payload, in db.execute('SELECT payload FROM documents'):
                        record(payload)
                for payload, in db.execute("SELECT payload FROM assets WHERE kind='table'"):
                    record(payload,True)
        index={cid:{doc:sorted(tags) for doc,tags in docs.items()} for cid,docs in index.items()}
        if cache:
            cache.parent.mkdir(parents=True,exist_ok=True)
            temporary=None
            try:
                with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=cache.parent,delete=False) as stream:
                    temporary=Path(stream.name)
                    json.dump(dict(signature=signature,mentions=index),stream,ensure_ascii=False)
                os.replace(temporary,cache)
            finally:
                if temporary and temporary.exists():temporary.unlink()
    for entry in catalog['files']:
        merged={doc:set(tags) for doc,tags in entry.get('document_tag_mentions',{}).items()}
        for doc,tags in index.get(entry['catalog_id'],{}).items():
            merged.setdefault(doc,set()).update(tags)
        if merged:
            entry['document_tag_mentions']={doc:sorted(tags) for doc,tags in merged.items()}
    catalog['tag_discovery']=dict(version=VERSION,indexed_entries=len(index),
        indexed_documents=sum(len(docs) for docs in index.values()),source_fields=['document_text','table_headers','table_cells'],
        numeric_prefix_candidates=True,exact_tag_verification_required=True,cache_hit=cache_hit)
    return catalog
