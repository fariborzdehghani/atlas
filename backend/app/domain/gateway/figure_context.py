"""Existing figure labels and conservative same-page header/body associations."""
import math
import re


def figure_context(asset):
    labels = asset.get('observed_labels')
    if labels is None:
        labels = (asset.get('figure_metadata') or {}).get('visible_text', '')
    return dict(context=str(asset.get('context') or '')[:800],
        observed_labels=str(labels or '')[:1200],
        bbox=asset.get('bbox'), page_bbox=asset.get('page_bbox'))


def box(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 4 or
            any(type(n) not in (int, float) or not math.isfinite(n) for n in value)):
        return None
    return value if value[2] > value[0] and value[3] > value[1] else None


def figure_parts(assets):
    """Caller supplies only permitted assets. Ambiguous geometry adds no links."""
    groups = {}
    for asset in assets:
        identity = asset.get('canonical_id') or asset.get('asset_id', '')
        rect, page = box(asset.get('bbox')), box(asset.get('page_bbox'))
        if (asset.get('kind') != 'figure' or not re.fullmatch(r'fig_[a-f0-9]{24}_p\d{4,}_[a-f0-9]{16}', identity)
                or not rect or not page or not (page[0] <= rect[0] < rect[2] <= page[2] and
                page[1] <= rect[1] < rect[3] <= page[3])):
            continue
        key = tuple(asset.get(k) for k in ('package_id','equipment','document_id','source_page'))
        if any(v is None for v in key):
            continue
        groups.setdefault(key, []).append((identity, asset, rect, page))
    result = {}
    for rows in groups.values():
        links = []
        for hi, header, h, page in rows:
            if ('tabular_figure' not in (header.get('quality_flags') or []) or
                    not (header.get('caption') or header.get('label')) or h[3]-h[1] > .25*(page[3]-page[1])):
                continue
            for bi, body, b, bp in rows:
                if (hi == bi or list(page) != list(bp) or body.get('caption') or body.get('label') or
                        'uncaptioned_graphic' not in (body.get('quality_flags') or [])):
                    continue
                overlap = max(0, min(h[2],b[2])-max(h[0],b[0])) / min(h[2]-h[0],b[2]-b[0])
                if (0 <= b[1]-h[3] <= .08*(page[3]-page[1]) and overlap >= .6 and
                        (b[2]-b[0])*(b[3]-b[1]) >= 3*(h[2]-h[0])*(h[3]-h[1]) and
                        b[3]-b[1] >= 2*(h[3]-h[1])):
                    links.append((hi,bi))
        for hi,bi in links:
            if sum(h == hi for h,b in links) != 1 or sum(b == bi for h,b in links) != 1:
                continue
            parts=[dict(asset_id=hi,role='header'),dict(asset_id=bi,role='graphic')]
            result[hi]=result[bi]=parts
    return result
