"""Persistent short references over unchanged canonical asset identities (stdlib only)."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import tempfile
import time

CANONICAL = re.compile(r'^(?:tbl|fig)_[0-9a-f]{24}_p\d{4,}_[0-9a-f]{16}$')
CANONICAL_IN_TEXT = re.compile(r'\b(?:tbl|fig)_[0-9a-f]{24}_p\d{4,}_[0-9a-f]{16}\b')
ALIAS = re.compile(r'^[FT]:\d{5,}$')
ALIAS_IN_TEXT = re.compile(r'\b[FT]:\d{5,}\b')


class AliasIndex:
    def __init__(self, aliases=None):
        self.aliases = {}
        self.reverse = {}
        self.merge(aliases or {})

    def merge(self, aliases):
        if not isinstance(aliases, dict):
            raise ValueError('Asset aliases must be an object')
        for alias, canonical in aliases.items():
            if not isinstance(alias, str) or not ALIAS.fullmatch(alias) or not isinstance(canonical, str) or not CANONICAL.fullmatch(canonical):
                raise ValueError('Malformed asset alias mapping')
            expected = 'fig_' if alias.startswith('F:') else 'tbl_'
            if not canonical.startswith(expected):
                raise ValueError('Asset alias kind mismatch')
            if alias in self.aliases and self.aliases[alias] != canonical:
                raise ValueError('Duplicate asset alias ownership: '+alias)
            if canonical in self.reverse and self.reverse[canonical] != alias:
                raise ValueError('Canonical asset has conflicting aliases: '+canonical)
            self.aliases[alias] = canonical
            self.reverse[canonical] = alias
        return self

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        return cls(data['aliases'])

    def resolve(self, reference, kind=None):
        if not isinstance(reference, str):
            raise KeyError('Malformed asset reference')
        if ALIAS.fullmatch(reference):
            canonical = self.aliases.get(reference)
            if canonical is None:
                raise KeyError('Unknown asset alias; no same-label fallback is performed')
        elif CANONICAL.fullmatch(reference):
            canonical = reference
        else:
            raise KeyError('Unknown or malformed asset reference')
        if kind and not canonical.startswith({'figure':'fig_', 'table':'tbl_'}[kind]):
            raise KeyError('Asset is not the requested kind')
        return canonical

    def reference(self, canonical):
        return self.reverse.get(canonical, canonical)

    def replace(self, text):
        return CANONICAL_IN_TEXT.sub(lambda m: self.reference(m[0]), text)

    def subset(self, canonicals):
        return AliasIndex({self.reverse[c]:c for c in canonicals})

    def payload(self):
        return dict(schema_version=1,
                    policy='Persistent global F:/T: assignments. Append new assets; never renumber or recycle aliases. Canonical IDs remain storage identities.',
                    aliases=self.aliases)


def save_aliases(path, index):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n', dir=path.parent, delete=False) as stream:
            name = stream.name
            json.dump(index.payload(), stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(name, path)
    finally:
        if name and Path(name).exists():
            Path(name).unlink()


@contextmanager
def allocation_lock(path, timeout=60):
    lock = Path(str(path)+'.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic()+timeout
    while True:
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise RuntimeError('Alias allocation is locked; check the exporting process: '+str(lock))
            time.sleep(0.1)
    try:
        os.write(descriptor, str(os.getpid()).encode('ascii'))
        os.close(descriptor)
        yield
    finally:
        lock.unlink(missing_ok=True)


def allocate_aliases(path, canonical_ids, seed_paths=()):
    """Serialize appends so concurrent package exports cannot reuse an alias."""
    path = Path(path)
    with allocation_lock(path):
        index = AliasIndex.load(path) if path.exists() else AliasIndex()
        for seed in seed_paths:
            if Path(seed).is_file():
                index.merge(AliasIndex.load(seed).aliases)
        ids = set(canonical_ids)
        if any(not CANONICAL.fullmatch(value) for value in ids):
            raise ValueError('Cannot alias a malformed canonical asset ID')
        for prefix, canonical_prefix in [('F','fig_'),('T','tbl_')]:
            number = max([int(ref.split(':')[1]) for ref in index.aliases if ref.startswith(prefix+':')]+[0])+1
            for canonical in sorted(c for c in ids if c.startswith(canonical_prefix) and c not in index.reverse):
                alias = f'{prefix}:{number:05d}'
                index.merge({alias:canonical})
                number += 1
        save_aliases(path, index)
        return index


class AliasCache:
    """Refresh immutable indexes only when portable mapping files change."""
    def __init__(self):
        self.signature = None
        self.index = AliasIndex()

    def get(self, paths):
        paths = sorted({Path(p).resolve() for p in paths if Path(p).is_file()})
        signature = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
        if signature != self.signature:
            index = AliasIndex()
            for path in paths:
                index.merge(AliasIndex.load(path).aliases)
            self.index, self.signature = index, signature
        return self.index
