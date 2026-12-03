"""Section-aware knowledge text with compact asset references; no prose inference."""
from __future__ import annotations

import re

VERSION = '2.0.0'
PAGE_HEADER = re.compile(r'^Source page (\d+); Equipment: (.*?); Document: (.*?); Document ID: (doc_[0-9a-f]{24})\s*$', re.M)
SECTION_CONTEXT = re.compile(r'^(.+?) \| Document (.*?) \| source page (\d+) \| (doc_[0-9a-f]{24})\s*$', re.M)
BOUNDED_CONTEXT = re.compile(r'^Source: (.*?) \| page (\d+) \| (doc_[0-9a-f]{24})[ \t]*$', re.M)
ASSET_LINE = re.compile(r'^Technical (?:figure|table):.*$', re.M)


def equipment_label(identity):
    """Shorten only authoritative folder identity, never incidental body mentions."""
    clean = re.sub(r'^\s*(?:\d+[.]\s*)+', '', identity).strip()
    match = re.match(r'([A-Z]{1,5}[- _]?\d{3,5})(?:\s+([A-D](?:[_/]?[A-D])+))?(?=\s|$)', clean)
    if match:
        tag = re.sub(r'[- _]', '-', match[1])
        suffix = match[2]
        if suffix:
            tag += ' '+'/'.join(re.findall(r'[A-D]', suffix))
        elif re.match(r'^(?:[A-D]|ST|I{1,3})(?:[-_/]|\b)', clean[match.end():].strip()):
            return clean  # Retain single-train/driver/other suffixes verbatim.
        # Multiple distinct equipment tags in an ownership folder must all survive.
        if len(set(re.findall(r'[A-Z]{1,5}[- _]?\d{3,5}', clean))) == 1:
            return tag
    return clean or identity


def compact_description(line, page, document):
    line = re.sub(r'\. Equipment: .*?; Document: .*?\.(?= Fields:| (?:Figure|Table) ID:)', '', line)
    line = re.sub(r'^Technical (figure|table):', lambda m: m[1].title()+':', line)
    return line+f' Source: {document}, p. {page}.'


def format_knowledge(text, aliases):
    headers = list(PAGE_HEADER.finditer(text))
    if not headers:
        return aliases.replace(text)
    pages = []
    prefix = text[:headers[0].start()].strip()
    for i, match in enumerate(headers):
        page, equipment, document, doc_id = match.groups()
        label = equipment_label(equipment)
        body = text[match.end():headers[i+1].start() if i+1 < len(headers) else len(text)].strip()
        body = ASSET_LINE.sub(lambda m: compact_description(m[0], page, document), body)
        context = f'{label} | Document {document} | source page {page} | {doc_id}'
        sections = []
        for part in re.split(r'(?=^#{1,6} )', body, flags=re.M):
            if not part.strip():
                continue
            lines = part.strip().splitlines()
            if re.match(r'^#{1,6} ', lines[0]):
                title = re.sub(r'^#{1,6}\s*', '', lines[0]).strip('* ')
                heading = f'### {title} — {label}'
                content = '\n'.join(lines[1:]).strip()
            else:
                heading = f'### Document {document}, page {page} — {label}'
                content = part.strip()
            sections.append(heading+'\n\n'+context+'\n\n'+content)
        if sections:
            pages.append('\n\n'.join(sections))
    formatted = '\n\n'.join(([prefix] if prefix else [])+pages)+'\n'
    return aliases.replace(formatted)


def source_segments(text):
    """Yield document/page-scoped bodies from both legacy and current exports."""
    bounded=list(BOUNDED_CONTEXT.finditer(text))
    if bounded:
        for index,match in enumerate(bounded):
            yield dict(document_id=match[3],source_page=int(match[2]),source_document=match[1],
                format_version='4.0.0',content=text[match.end():bounded[index+1].start() if index+1<len(bounded) else len(text)])
        return
    headers = list(PAGE_HEADER.finditer(text))
    if headers:
        for i, match in enumerate(headers):
            yield dict(document_id=match[4], source_page=int(match[1]), equipment=match[2],
                       source_document=match[3], format_version='legacy',
                       content=text[match.end():headers[i+1].start() if i+1 < len(headers) else len(text)])
    else:
        contexts = list(SECTION_CONTEXT.finditer(text))
        def heading_start(match):
            index = text.rfind('\n### ', 0, match.start())
            if index >= 0:
                return index+1
            return 0 if text.startswith('### ') else match.start()
        for i, match in enumerate(contexts):
            end = heading_start(contexts[i+1]) if i+1 < len(contexts) else len(text)
            heading = text[heading_start(match):match.start()].strip()
            yield dict(document_id=match[4], source_page=int(match[3]), equipment=match[1],
                       source_document=match[2], format_version=VERSION,
                       content=heading+'\n\n'+text[match.end():end])
