"""Public operation history. Never contains model reasoning or provider secrets."""

import asyncio
import re
import time
from datetime import datetime, timezone


REVIEW_TITLE = "بررسی کافی بودن شواهد"
RESULT_TITLE = "جمع بندی جستجو"
STEP_TITLES = {
    "review": REVIEW_TITLE, "result": RESULT_TITLE,
    "erp_schema": "شناسایی اطلاعات مرتبط در سامانه جامع",
    "erp_query": "بررسی اطلاعات در سامانه جامع",
}
COMPREHENSIVE_SYSTEM_LIMITATION = "بخشی از اطلاعات در سامانه جامع قابل تأیید نبود."


async def stream_research(run):
    """Stream real operations and cancel outstanding work when the turn closes."""
    queue = asyncio.Queue()
    trace = ResearchTrace(lambda kind, data: queue.put_nowait((kind, data)))
    task = asyncio.create_task(run(trace))
    task.add_done_callback(lambda _: queue.put_nowait(("_finished", None)))
    try:
        while not task.done() or not queue.empty():
            try:
                item = await asyncio.wait_for(queue.get(), timeout=5)
            except TimeoutError:
                yield "heartbeat", {}
                continue
            if item[0] != "_finished":
                yield item
        yield "result", await task
    finally:
        if not task.done():
            task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


class ResearchTrace:
    def __init__(self, emit):
        self.emit = emit
        self.entries = {}
        self.started = {}

    def start(self, kind, title, detail="", **data):
        ident = str(len(self.entries) + 1)
        self.started[ident] = time.monotonic()
        self.entries[ident] = dict(
            id=ident, kind=kind, title=title, detail=detail, state="running",
            started_at=datetime.now(timezone.utc).isoformat(), **data,
        )
        self.emit("activity", dict(self.entries[ident]))
        self.emit("status", title + "…")
        return ident

    def finish(self, ident, detail="", state="complete", **data):
        entry = self.entries[ident]
        entry.update(state=state, detail=detail,
                     elapsed_ms=round((time.monotonic() - self.started[ident]) * 1000), **data)
        self.emit("activity", dict(entry))
        active = next(
            (item for item in reversed(self.entries.values()) if item["state"] == "running"),
            None,
        )
        if active:
            self.emit("status", active["title"] + "…")


def public_source(source):
    result = {key: value for key, value in source.items() if key not in {"text", "site", "equipment"}}
    if source.get("text") and not result.get("content"):
        result["content"] = source["text"]
    if result.get("source_title") and result["source_title"] != result.get("title"):
        result.setdefault("file_title", result.get("title"))
        result["title"] = result["source_title"]
    return result


def number_final_sources(result):
    """Assign passage numbers and resolve their related references before generation."""
    numbers = {item["number"]: n for n, item in enumerate(result["sources"], 1)}
    if all(before == after for before, after in numbers.items()):
        return result
    result = {**result, "sources": [{**s, "number": numbers[s["number"]]} for s in result["sources"]]}
    if drawing := result.get("indexed_drawing"):
        result["indexed_drawing"] = {**drawing, "source": numbers[drawing["source"]]}
    if phase := result.get("operating_phase_evidence"):
        result["operating_phase_evidence"] = {**phase, "passages": [numbers[n] for n in phase["passages"] if n in numbers]}
    if check := result.get("procedure_check"):
        result["procedure_check"] = {key: [
            {**ref, "source": numbers[ref["source"]]} if "source" in ref else ref
            for ref in refs if "source" not in ref or ref["source"] in numbers
        ] for key, refs in check.items()}
    return result


def cited_originals(message):
    """Only carry identifiers for passages actually cited in the last answer."""
    if not message or message.role != "assistant" or message.attributes.get("status", "complete") != "complete":
        return {}
    numbers = {int(n) for n in re.findall(r"\[(\d{1,3})\]", message.content)}
    originals = {}
    for source in message.attributes.get("sources", []):
        if source.get("number") in numbers and source.get("document_id"):
            ids = originals.setdefault(source["document_id"], [])
            original = source.get("source_document_id") or ""
            if original not in ids:
                ids.append(original)
    return originals


def previous_source_context(messages):
    # A limited answer may have wandered to a different manual. Keep the
    # nearest completed answer's citations available across that interruption.
    recent = {}
    for message in reversed(messages[-8:]):
        if message.role != "assistant":
            continue
        if message.attributes.get("studio") or message.attributes.get("knowledge") is False:
            break
        cited = cited_originals(message)
        if message.attributes.get("research_complete") is not False and message.attributes.get("status", "complete") == "complete":
            scope = message.attributes.get("scope", {})
            return {"_previous_citations": cited or recent, "_previous_document_question": bool(
                len(cited) == 1 and scope.get("scope") == "general" and not scope.get("equipment")
                and not scope.get("sites") and not scope.get("blocked_scope")
            )}
        if not recent:
            recent = cited
    return {"_previous_citations": recent}


def source_cards(sources):
    return [public_source({key: source.get(key) for key in (
        "number", "document_id", "chunk_id", "title", "source_title", "page", "excerpt",
        "excerpt_truncated", "context_truncated", "score",
    )}) for source in sources[:40]]


def public_message_attributes(attributes):
    result = dict(attributes)
    for key in ("agent_engine", "chat_mode", "mode"):
        result.pop(key, None)
    if "sources" in result:
        result["sources"] = [public_source(source) for source in result["sources"]]
    if result.get("routing_mode") == "erp" and result.get("research_limitations"):
        result["research_limitations"] = [COMPREHENSIVE_SYSTEM_LIMITATION]
    if "research" in result:
        result["research"] = []
        for step in attributes["research"]:
            public_step = dict(step)
            if step.get("kind") in STEP_TITLES:
                public_step["title"] = STEP_TITLES[step["kind"]]
            if step.get("kind") == "erp_schema" and step.get("detail") == "ساختار قابل مشاهده بررسی شد.":
                public_step["detail"] = "مسیر بررسی اطلاعات مشخص شد."
            if step.get("kind") in {"erp_schema", "erp_query"} and step.get("detail") == "این خواندن کامل نشد.":
                public_step["detail"] = "این مرحله از بررسی کامل نشد."
            if step.get("kind") == "erp_query" and str(step.get("detail", "")).endswith(" ردیف خوانده شد."):
                public_step["detail"] = "اطلاعات مرتبط بررسی شد."
            if "sources" in step:
                public_step["sources"] = [public_source(source) for source in step["sources"]]
            result["research"].append(public_step)
    return result


def document_cards(documents):
    return [{"title": getattr(doc, "title", "سند"), "document_id": doc.id,
             "filename": getattr(doc, "filename", "")} for doc in documents[:100]]


def finish_history(attributes, state):
    """Close unfinished operations on completion, cancellation and errors."""
    changed = []
    for entry in attributes.get("research", []):
        if entry["state"] == "running":
            entry.update(state=state, elapsed_ms=max(0, round((
                datetime.now(timezone.utc) - datetime.fromisoformat(entry["started_at"])
            ).total_seconds() * 1000)))
            changed.append(entry)
    return changed


TOOL_TITLES = {
    "plan_asset": ("asset_plan", "انتخاب منبع بعدی برای بررسی"),
    "search_assets": ("assets", "جست‌وجوی تصاویر و جدول‌ها"),
    "get_table": ("table", "خواندن ردیف‌های جدول"),
    "get_table_value": ("table", "استخراج مقدار دقیق از جدول"),
    "show_figures": ("figure", "آماده‌سازی تصاویر مرتبط"),
    "inspect_figure": ("vision", "بررسی تصویر با مدل بینایی"),
}


def asset_progress(trace):
    """Translate validated tool outputs into small, user-facing records."""
    def progress(stage, tool, output=None):
        if stage == "start":
            kind, title = TOOL_TITLES[tool]
            query = (output or {}).get("query")
            search_kind = (output or {}).get("kind")
            return trace.start(
                kind, title,
                **({"query": query[:1000]} if isinstance(query, str) else {}),
                **({"search_kind": search_kind} if search_kind in ("figure", "table", "all") else {}),
            )
        ident, result = output
        if stage == "error":
            detail = {
                "deadline": "مهلت بررسی منبع تمام شد.",
                "provider": "سرویس مدل درخواست بررسی را کامل نکرد.",
                "asset_scope": "این منبع در محدودهٔ مجاز بررسی نبود.",
                "asset_missing": "فایل منبع برای بررسی در دسترس نبود.",
                "unverified_reference": "ارجاع هنوز با شواهد یا جست‌وجوی کامل در محدوده تأیید نشده بود.",
                "invalid_asset_action": "شناسه یا پارامترهای اقدام برای بررسی معتبر نبود.",
                "repeated_search": "این جست‌وجو قبلاً در همین محدوده انجام شده بود.",
            }.get(result, "این بررسی نتیجهٔ تأییدشده‌ای نداشت.")
            trace.finish(ident, detail, state="limited" if result == "repeated_search" else "error",
                         error_code=result)
            return
        cards = []
        if tool == "plan_asset":
            trace.finish(ident)
            return
        if tool == "inspect_figure":
            cards = [{k: result.get(k) for k in ("title", "source", "page", "reference")}]
            detail = result.get("reading") or {
                "vision_provider": "سرویس مدل بینایی درخواست را کامل نکرد.",
                "image_processing": "آماده‌سازی فایل تصویر برای مدل ناموفق بود.",
                "diagram_reading": "خوانش ساختاری نقشه کامل نشد.",
            }.get(result.get("error_code"), "مدل متن قابل استفاده‌ای از تصویر برنگرداند.")
            state = "complete" if result.get("reading") else "limited"
        elif tool == "get_table_value":
            detail = f"مقدار عین منبع: {result.get('value', '')}"
            cards = [{k: result.get(k) for k in ("title", "source", "page", "reference", "row_index", "header")}]
            state = "complete"
        elif tool == "get_table":
            detail = f"{len(result.get('rows', []))} ردیف بررسی شد؛ تعداد کل ردیف‌ها: {result.get('total_rows', 'نامشخص')}."
            cards = [{k: result.get(k) for k in ("title", "source", "page", "reference", "offset")}]
            state = "complete"
        elif tool == "show_figures":
            cards = [{k: item.get(k) for k in ("title", "source", "page", "reference")}
                     for item in result.get("figures", [])]
            detail, state = f"{len(cards)} تصویر مرتبط آماده شد.", "complete"
        else:
            matches = result.get("results", [])
            cards = [{"title": item.get("title") or item.get("caption") or "منبع مرتبط",
                      "page": item.get("source_page"), "reference": item.get("reference")}
                     for item in matches[:24]]
            detail, state = f"{len(matches)} گزینه برای بررسی پیدا شد؛ ارتباط آن‌ها باید تأیید شود.", "complete"
            if result.get("no_new_candidates"):
                detail, state = "این جست‌وجو گزینهٔ تازه‌ای برای بررسی پیدا نکرد.", "limited"
        for card in cards:
            if not card.get("reference"):
                card["reference"] = result.get("table_id")
            source = card.get("source")
            if isinstance(source, dict):
                card["source"] = source.get("source_pdf") or source.get("title") or "جدول منبع"
                card["page"] = source.get("source_page") or card.get("page")
            if not card.get("title"):
                card["title"] = card.get("source") or "منبع"
        fields = {"error_code": result["error_code"]} if result.get("error_code") else {}
        if tool == "search_assets":
            fields.update(total_matches=result.get("total_matches"), complete_kinds=result.get("complete_kinds"))
        trace.finish(ident, detail[:4000 if tool == "inspect_figure" else 3000],
                     state=state, assets=cards, **fields)
    return progress
