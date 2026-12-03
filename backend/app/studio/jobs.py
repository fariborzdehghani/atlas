"""Durable Studio jobs and source-bound download authorization."""

import asyncio
import logging
from contextlib import aclosing, suppress
from datetime import timedelta
from itertools import zip_longest

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import SQLAlchemyError

from .. import agent, native_agent
from ..auth import documents_for
from ..db import Chunk, Conversation, DB, Message, StudioFile, StudioJob, User, now, uid
from ..ingestion import tokenize
from ..modules.figures import figure_file
from ..modules.registry import asset_owner
from ..modules.tables import table_read
from ..providers import ProviderError, agent_engine_for, complete, config, pick
from ..retrieval import retrieve
from .draft import freeze, load_for_render, public_draft
from .plan import Evidence, Figure, Table, make_plan
from .render import render
from .research import CoverageError, Research, prepare_deck, prepare_summary
from .visual import source_image
from .slide_count import MAX_SLIDES, SLIDE_BATCH_SIZE, requested_slide_count, validate_slide_count
from .slide_language import requested_slide_language

log = logging.getLogger("atlas.studio")
JOB_TIMEOUT = 640
STAGED_RESEARCH_TIMEOUT = 1100
LEASE_DURATION = timedelta(minutes=14)
MAX_EVIDENCE_CHARS = 33_000
HEARTBEAT_SECONDS = 5
PROGRESS_TITLES = {
    "files": "یافتن فایل‌های مرتبط", "chunks": "جست‌وجوی بخش‌های مرتبط در منابع",
    "review": "بررسی کافی بودن شواهد", "finding": "بررسی شواهد قابل استناد",
    "assets": "جست‌وجوی تصاویر و جدول‌ها", "asset_plan": "انتخاب منبع بعدی برای بررسی",
    "table": "خواندن جدول منبع", "figure": "آماده‌سازی تصاویر مرتبط",
    "vision": "بررسی محتوای تصویر", "result": "جمع‌بندی منابع پیدا‌شده",
}
EVIDENCE_WARNINGS = {
    "no_material": "برای این خروجی مدرک مرتبطی به دست نیامد. محتوای آن چارچوبی برای بررسی است.",
    "unsupported": "مطالب بازیابی‌شده برای مستند کردن این درخواست کافی نبودند. خروجی یک چارچوب بررسی است.",
    "incomplete": "مواردی که منابع پشتیبانی نکردند از خروجی حذف شدند.",
    "limited_content": "شواهد قابل استناد برای ارائهٔ کامل کافی نبود؛ خروجی فعلی فقط مطالب تأییدشدهٔ موجود را شامل می‌شود.",
}


def enqueue(db, question, answer, body, provider, *, default_model_only=False):
    request = {
        "kind": body.artifact, "question": question.id, "provider": provider["id"],
        "knowledge": body.knowledge, "kb_ids": body.kb_ids, "mode": body.mode,
        "engine": agent_engine_for(provider),
        "attachments": list(dict.fromkeys(question.attributes.get("active_attachments", body.attachments))),
    }
    if default_model_only:
        request["default_model_only"] = True
    job = StudioJob(id=answer.id, request=request)
    db.add(job)
    return job


def remove_for_messages(db, message_ids):
    if isinstance(message_ids, (list, tuple)) and not message_ids:
        return
    ids = list(db.scalars(select(StudioJob.id).where(StudioJob.id.in_(message_ids)).with_for_update()))
    if ids:
        db.execute(delete(StudioFile).where(StudioFile.job_id.in_(ids)))
        db.execute(delete(StudioJob).where(StudioJob.id.in_(ids)))


def can_read_result(db, user, job):
    ids = set(job.result.get("document_ids", ()))
    return not ids or ids == {doc.id for doc in documents_for(db, user, document_ids=ids) if doc.status == "ready"}


def public_job(db, user, job):
    result = {"id": job.id, "kind": job.request["kind"], "status": job.status, "phase": job.phase,
              "model_id": job.request.get("provider")}
    if job.request.get("default_model_only"):
        result["default_model_only"] = True
    if job.status in {"queued", "processing"}:
        if job.phase != "render" and job.request.get("feedback"):
            result["feedback"] = job.request["feedback"][-1:]
        result["progress"] = {
            "started_at": job.updated_at.isoformat(), "updates": [],
            **job.result.get("progress", {}), "heartbeat_at": job.updated_at.isoformat(),
        }
    if job.status == "error":
        result["error"] = job.error
    snapshot = job.result.get("draft")
    if snapshot or job.status == "ready":
        if not can_read_result(db, user, job):
            return {**result, "status": "error", "error": "دسترسی به منابع این خروجی در دسترس نیست."}
        if job.status == "ready":
            result.update({key: job.result[key] for key in ("title", "files", "warning", "sources")})
        elif job.status in {"review", "error"} and not job.result.get("approved_version"):
            result.update(draft=public_draft(job.request["kind"], snapshot),
                          title=snapshot["plan"]["title"], warning=job.result.get("warning", ""),
                          feedback=job.request.get("feedback", []))
    if job.status == "error" and job.result.get("approved_version"):
        result["can_restart"] = True
    if job.status in {"review", "ready", "error"}:
        for key in ("coverage_gaps", "slide_count"):
            if key in job.result:
                result[key] = job.result[key]
    return result


def _history(db, job):
    answer = db.get(Message, job.id)
    question = db.get(Message, job.request["question"])
    if not answer or not question or answer.conversation_id != question.conversation_id:
        raise ValueError("Artifact messages are missing")
    conversation = db.get(Conversation, question.conversation_id)
    user = db.get(User, conversation.user_id) if conversation else None
    if not user or not user.active:
        raise ValueError("Artifact owner is unavailable")
    rows = list(reversed(list(db.scalars(
        select(Message).where(
            Message.conversation_id == conversation.id,
            or_(Message.created_at < question.created_at,
                (Message.created_at == question.created_at) & (Message.id <= question.id)),
        ).order_by(Message.created_at.desc(), Message.id.desc()).limit(20)
    ))))
    history = [{"role": row.role, "content": row.content}
               for row in rows if row.role in {"user", "assistant"} and row.content.strip()]
    return user, history


def _attachment_text(db, docs, query):
    terms = set(tokenize(query[:4000]))
    for doc in docs:
        chunks = list(db.scalars(select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.ordinal).limit(500)))
        ranked = sorted(chunks, key=lambda chunk: -len(terms.intersection(tokenize(chunk.text))))
        for chunk in list({chunk.id: chunk for chunk in [*chunks[:2], *ranked[:5]]}.values()):
            yield {
                "document_id": doc.id, "chunk_id": chunk.id, "title": doc.title,
                "page": chunk.page, "site": doc.site, "equipment": doc.equipment,
                "text": chunk.text,
            }


async def _research(db, user, cfg, provider, request, history, attachments, text, progress=None):
    if not request["knowledge"]:
        return [], []
    if request["kind"] == "slides":
        cfg = {**cfg, "system_prompt": cfg["system_prompt"] + (
            "\nResearch for a substantive presentation, with enough detail for multiple slides by default. "
            "Respect an explicitly requested short presentation. "
            "Within the authorized scope, gather distinct original passages covering the requested "
            "topic's purpose, components, operation, monitoring and relevant findings where available. "
            "Use focused follow-up searches for missing aspects; avoid stopping at one generic fact. "
            "Do not broaden equipment identity, source permissions or page grants."
        )}
    if request["mode"] == "legacy":
        passages, _, _, _ = await retrieve(db, user, cfg, history, request["kb_ids"])
        return passages, []
    research = native_agent.research if request["engine"] == "native" else agent.research
    options = {"ensure_passages": True} if request["engine"] == "native" and request["kind"] == "slides" else {}
    # Keep a background output isolated from the scope cache used by live chat.
    async with asyncio.timeout(310), aclosing(research(
        db, user, cfg, provider, history, knowledge=True, kb_ids=request["kb_ids"],
        context_id=None, attached=attachments, attachment_sources=text, previous_assets=(), **options,
    )) as activity:
        async for kind, result in activity:
            if kind == "activity" and progress:
                await asyncio.to_thread(progress, result)
            if kind == "result":
                return result["sources"], result["assets"]
    return [], []


def _evidence(db, user, cfg, attached, passages, assets):
    evidence, figures, tables = {}, {}, {}
    consumed, seen = 0, set()
    for source in passages:
        ident = source["chunk_id"]
        allowance = min(3700, MAX_EVIDENCE_CHARS - consumed)
        if ident in seen or allowance < 100 or len(evidence) >= 26:
            continue
        text = source["text"][:allowance].strip()
        if not text:
            continue
        label = f"S{len(evidence) + 1}"
        evidence[label] = Evidence(label, source["document_id"],
                                   source.get("source_title") or source["title"], source["page"], text)
        consumed += len(text)
        seen.add(ident)
    attached_ids = {doc.id for doc in attached}
    candidates = [(doc.id, "table" if doc.attributes.get("table") else "figure", {doc.id})
                  for doc in attached if doc.attributes.get("table") or doc.attributes.get("figure")]
    candidates += [(item["reference"], item["kind"], {item["document_id"]} if item.get("document_id") else None)
                   for item in assets if item.get("kind") in {"table", "figure"}]
    touched = set()
    for ref, kind, permitted in candidates:
        if ref in touched:
            continue
        touched.add(ref)
        try:
            if kind == "figure" and len(figures) < 5:
                item, path, owner = figure_file(db, user, cfg, ref, permitted)
                caption = str(item.get("caption") or item.get("title") or owner.title)[:500]
                ident, sid = f"F{len(figures) + 1}", f"S{len(evidence) + 1}"
                source_title = str(item.get("source_pdf") or owner.title)[:500]
                source = Evidence(sid, owner.id, source_title, item.get("source_page"), "")
                figures[ident] = Figure(ident, source, source_image(path), caption, ref)
                evidence[sid] = source
            if kind == "table" and len(tables) < 5:
                item, _, owner = asset_owner(db, user, cfg, ref, permitted)
                original = next((value for value in assets if value.get("reference") == ref and value["kind"] == "table"), None)
                if ref in attached_ids:
                    original = table_read(db, user, cfg, ref, 0, 10, {owner.id})
                # Only rows already read by the scoped agent (or the attached
                # original) are offered to the planner. Never widen page grants.
                if not original or any("alignment_unverified" in flag for flag in original.get("quality_flags", [])):
                    continue
                headers = original["headers"][:12]
                rows = [[str(cell)[:125] for cell in row[:12]] for row in original["rows"][:10]
                        if len(row) == len(original["headers"])]
                if not headers or not rows:
                    continue
                sid, ident = f"S{len(evidence) + 1}", f"T{len(tables) + 1}"
                lines = [" | ".join(headers)] + [" | ".join(row) for row in rows]
                caption = str(item.get("source_pdf") or original.get("title") or owner.title)[:500]
                source = Evidence(sid, owner.id, caption, item.get("source_page"), "\n".join(lines))
                evidence[sid] = source
                tables[ident] = Table(ident, source, headers, rows, ref)
        except (KeyError, PermissionError, ValueError, OSError):
            log.info("A scoped Studio asset is unavailable")
    return evidence, figures, tables


def _update_progress(ident, lease, *, phase=None, update=None):
    with DB() as db:
        job = db.get(StudioJob, ident, with_for_update=True)
        if not job or job.lease != lease or job.status != "processing":
            return False
        if phase:
            job.phase = phase
        if update:
            progress = job.result.get("progress", {})
            updates = [item for item in progress.get("updates", []) if item["id"] != update["id"]]
            job.result = {**job.result, "progress": {**progress, "updates": [*updates, update][-4:]}}
        job.updated_at = now()
        db.commit()
        return True


def _record_activity(ident, lease, entry):
    # Only operational labels and counts are persisted here: never queries,
    # filenames, excerpts, model reasoning, or unrestricted tool output.
    kind = entry.get("kind")
    title = PROGRESS_TITLES.get(kind)
    if not title:
        return
    state = entry.get("state")
    detail = ""
    if state == "complete":
        if kind == "files" and type(entry.get("document_count")) is int:
            detail = f"{entry['document_count']} فایل برای بررسی انتخاب شد."
        elif kind == "chunks" and isinstance(entry.get("sources"), list):
            detail = f"{len(entry['sources'])} بخش مرتبط پیدا شد."
        else:
            detail = title + " انجام شد."
    elif state in {"limited", "error"}:
        detail = title + " کامل نشد؛ ادامه با شواهد موجود."
    _update_progress(ident, lease, update={
        "id": "research-" + str(entry.get("id", ""))[:40], "text": detail or title,
        "state": state if state in {"complete", "limited", "error"} else "running",
    })


def _set_phase(ident, lease, phase):
    text = {"design": "در حال تنظیم محتوای پیش‌نویس.",
            "render": "پیش‌نویس تأیید شد؛ در حال ساخت فایل و پیش‌نمایش."}[phase]
    return _update_progress(ident, lease, phase=phase,
                            update={"id": phase, "text": text, "state": "running"})


async def _heartbeat(ident, lease):
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            if not await asyncio.to_thread(_update_progress, ident, lease):
                return
        except SQLAlchemyError:
            log.warning("Studio progress heartbeat could not be saved")


def _slide_count(original, request):
    if request["kind"] != "slides":
        return None
    for prompt in reversed(request.get("feedback", [])):
        count = requested_slide_count(prompt)
        if count is not None:
            return count
    return request.get("prior_slide_count", requested_slide_count(original))


def _staged_research(request, count):
    use_sources = request["knowledge"] or bool(request["attachments"])
    if request["kind"] == "slides":
        return use_sources and count != 1
    return use_sources and request["mode"] == "agent"


async def _prepare(ident, lease, request):
    with DB() as db:
        job = db.get(StudioJob, ident)
        if not job:
            return
        user, history = _history(db, job)
        feedback = request.get("feedback", [])
        original = history[-1]["content"]
        slide_language = requested_slide_language(original, *feedback) if request["kind"] == "slides" else None
        slide_count = _slide_count(original, request)
        validate_slide_count(slide_count)
        previous = None
        if feedback:
            if snapshot := job.result.get("draft"):
                if not can_read_result(db, user, job):
                    raise ProviderError("دسترسی به منابع پیش‌نویس در دسترس نیست.")
                previous = public_draft(request["kind"], snapshot)
                previous.pop("version")
                previous.update({key: snapshot["plan"][key] for key in ("style", "theme")})
            context = "\n".join(instruction[:1800] for instruction in feedback[:-1])[-5500:]
            if context:
                history.append({"role": "user", "content": context})
            history.append({"role": "user", "content": feedback[-1]})
        cfg = config(db, reveal=True)
        provider = pick(cfg, explicit=request["provider"])
        if not provider or provider["kind"] != "chat":
            raise ProviderError("مدل انتخاب‌شده برای ساخت خروجی در دسترس نیست.")
        cfg["default_chat_id"] = provider["id"]
        doc_ids = set(request["attachments"])
        attached = documents_for(db, user, document_ids=doc_ids) if doc_ids else []
        if {doc.id for doc in attached if doc.status == "ready"} != doc_ids:
            raise ProviderError("حداقل یکی از پیوست‌های این پیام در دسترس نیست.")
        # Short revisions such as "make it more concise" still refer to
        # the original topic. Include both when resolving source scope.
        research_history = history
        if feedback:
            research_history = [*history[:-1], {
                "role": "user",
                "content": original[:4200] + "\nRequested revision: " + feedback[-1],
            }]
    prompt_history = [{"role": row["role"], "content": row["content"][:(7500 if i == len(history) - 1 else 1400)]}
                      for i, row in enumerate(history[-12:], len(history) - min(len(history), 12))]
    gaps = []
    if _staged_research(request, slide_count):
        async def progress(stage, done, total):
            text = {
                "topics": f"{done} موضوع برای بررسی منابع مشخص شد.",
                "findings": f"{done} بخش خوانده شد و {total} یافتهٔ قابل استناد به دست آمد.",
                "slides": f"محتوای {done} از {total} اسلاید آماده شد.",
            }[stage]
            await asyncio.to_thread(_update_progress, ident, lease, update={
                "id": stage, "text": text, "state": "running",
            })

        with DB() as db:
            research = Research(db, user, cfg, provider, complete, request, research_history, attached, progress,
                                slide_language=slide_language)
            load_assets = lambda assets: _evidence(db, user, cfg, attached, [], assets)
            design_phase = lambda: _set_phase(ident, lease, "design")
            if request["kind"] == "slides":
                content, gaps = await prepare_deck(
                    research, prompt_history, slide_count, previous, load_assets, design_phase
                )
            else:
                content, gaps = await prepare_summary(research, prompt_history, previous, load_assets, design_phase)
            if not content:
                return
        evidence = content.sources
    else:
        with DB() as db:
            attached_text = list(_attachment_text(db, attached, research_history[-1]["content"]))
            knowledge_text, assets = await _research(db, user, cfg, provider, request, research_history, attached,
                                                     attached_text, lambda entry: _record_activity(ident, lease, entry))
            passages = [source for pair in zip_longest(attached_text, knowledge_text) for source in pair if source]
            evidence, figures, tables = _evidence(db, user, cfg, attached, passages, assets)
        if not _set_phase(ident, lease, "design"):
            return
        content = await make_plan(complete, provider, request["kind"], prompt_history, evidence, figures, tables,
                                  request["knowledge"] or bool(doc_ids), slide_count=slide_count, previous_draft=previous,
                                  slide_language=slide_language)
    result = {
        "draft": freeze(content, uid()),
        "document_ids": sorted(doc_ids | {entry.document_id for entry in evidence.values()}),
        "warning": EVIDENCE_WARNINGS.get(content.evidence_gap, ""),
    }
    if gaps:
        result["coverage_gaps"] = gaps
    if content.kind == "slides":
        result["slide_count"] = len(content.plan.sections) + (not content.single_slide)
    with DB() as db:
        current = db.get(StudioJob, ident, with_for_update=True)
        if not current or current.lease != lease:
            return
        current.status, current.phase, current.result, current.lease = "review", "review", result, ""
        current.updated_at = now()
        db.commit()


async def _render_approved(ident, lease):
    with DB() as db:
        job = db.get(StudioJob, ident)
        if not job or job.lease != lease:
            return
        snapshot = job.result.get("draft")
        approved = job.result.get("approved_version")
        if not snapshot or snapshot["version"] != approved:
            raise ProviderError("پیش‌نویس معتبر و تأییدشده‌ای برای ساخت فایل وجود ندارد.")
        user, _ = _history(db, job)
        if not can_read_result(db, user, job):
            raise ProviderError("دسترسی به منابع پیش‌نویس در دسترس نیست.")
        content = load_for_render(db, user, config(db, reveal=True), job.request["kind"], snapshot)
        document_ids = job.result["document_ids"]
        coverage_gaps = job.result.get("coverage_gaps")
        slide_count = job.result.get("slide_count")
    if not _set_phase(ident, lease, "render"):
        return
    files, warning = await asyncio.to_thread(render, content)
    source_result = [{"label": key, "title": source.title, "page": source.page}
                     for key, source in content.sources.items()]
    result = {
        "title": content.plan.title,
        "sources": source_result,
        "document_ids": document_ids,
        "files": [{"name": f.name, "label": f.label, "preview": f.preview, "download": f.download,
                   **({"template": f.template} if f.template else {})} for f in files],
        "warning": " ".join(filter(None, (EVIDENCE_WARNINGS.get(content.evidence_gap), warning))),
        "approved_version": approved,
    }
    if coverage_gaps:
        result["coverage_gaps"] = coverage_gaps
    if slide_count is not None:
        result["slide_count"] = slide_count
    with DB() as db:
        current = db.get(StudioJob, ident, with_for_update=True)
        if not current or current.lease != lease:
            return
        if not can_read_result(db, user, current):
            raise ProviderError("دسترسی به منابع پیش‌نویس در دسترس نیست.")
        db.add_all([StudioFile(job_id=ident, name=f.name, mime=f.mime, data=f.data) for f in files])
        current.status, current.phase, current.result, current.updated_at = "ready", "ready", result, now()
        current.lease = ""
        db.commit()

async def process_one():
    with DB() as db:
        job = db.scalar(select(StudioJob).where(or_(
            StudioJob.status == "queued",
            (StudioJob.status == "processing") & (StudioJob.updated_at < now() - LEASE_DURATION),
        )).order_by(StudioJob.created_at).limit(1).with_for_update(skip_locked=True))
        if not job:
            return False
        ident, request, lease = job.id, job.request, uid()
        question = db.get(Message, request["question"]) if request["kind"] == "slides" else None
        slide_count = _slide_count(question.content, request) if question else None
        approved = bool(job.result.get("approved_version") and job.result.get("draft"))
        batches = (min(slide_count, MAX_SLIDES) - 2) // SLIDE_BATCH_SIZE if slide_count else 0
        base_timeout = STAGED_RESEARCH_TIMEOUT if not approved and _staged_research(request, slide_count) else JOB_TIMEOUT
        timeout = min(1800, base_timeout + 120 * max(0, batches))
        job.status, job.phase, job.lease, job.updated_at = "processing", "render" if approved else "research", lease, now()
        job.result = {**job.result, "progress": {"started_at": job.updated_at.isoformat(), "updates": []}}
        db.commit()
    heartbeat = asyncio.create_task(_heartbeat(ident, lease))
    try:
        async with asyncio.timeout(timeout):
            if approved:
                await _render_approved(ident, lease)
            else:
                await _prepare(ident, lease, request)
    except asyncio.CancelledError:
        with DB() as db:
            job = db.get(StudioJob, ident, with_for_update=True)
            if job and job.lease == lease and job.status == "processing":
                job.status, job.phase, job.lease, job.updated_at = "queued", "render" if approved else "queued", "", now()
                db.commit()
        raise
    except Exception as exc:
        if isinstance(exc, ProviderError):
            message = str(exc)
        elif isinstance(exc, TimeoutError):
            message = "مهلت ساخت خروجی به پایان رسید. دوباره تلاش کنید."
        else:
            log.exception("Studio output could not be generated")
            message = "ساخت خروجی کامل نشد. ورودی‌ها را بررسی کنید و دوباره تلاش کنید."
        with DB() as db:
            job = db.get(StudioJob, ident, with_for_update=True)
            if job and job.lease == lease:
                if isinstance(exc, CoverageError):
                    job.result = {**job.result, "coverage_gaps": exc.topics}
                job.status, job.phase, job.error, job.updated_at = "error", "error", message, now()
                db.commit()
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat
    return True
