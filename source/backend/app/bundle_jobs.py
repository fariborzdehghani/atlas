"""Durable receipt for the configured bundle's on-demand import."""

import logging

from fastapi import HTTPException
from sqlalchemy import text

from .config import settings
from .db import AppSetting, User, uid
from .providers import config
from .v5_registration import LOCK_KEY, registration_session

KEY = "bundle-import"
ACTIVE = {"queued", "running"}
# Progress is advisory. The request and outcome survive API restarts in PostgreSQL.
progress = {}


def public_job(row):
    if row is None:
        return None
    job = row.value
    result = {key: job[key] for key in ("id", "kb_id", "status", "count", "error") if key in job}
    if job["status"] == "running":
        result.update(progress.get(job["id"], {}))
    return result


def enqueue(db, body, user):
    # This lock covers only the short enqueue transaction, never validation.
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY + 1})
    row = db.get(AppSetting, KEY)
    if row and row.value["status"] in ACTIVE:
        if (row.value["kb_id"], row.value["refresh"]) == (body.kb_id, body.refresh):
            return public_job(row)
        raise HTTPException(409, "ورود بسته دیگری در حال انجام است.")
    cfg = config(db)
    if not cfg["bundle_path"]:
        raise HTTPException(422, "مسیر بسته استخراج را در تنظیمات مشخص کنید.")
    row = row or AppSetting(key=KEY)
    row.value = {"id": uid(), "kb_id": body.kb_id, "refresh": body.refresh, "user_id": user.id,
                 "status": "queued", "paths": [cfg["bundle_path"], settings.assets_path, settings.qdrant_manifest]}
    db.add(row)
    db.commit()
    return public_job(row)


def process_one():
    from .main import ImportBody, import_bundle

    with registration_session(wait=True) as db:
        row = db.get(AppSetting, KEY)
        if row is None or row.value["status"] not in ACTIVE:
            return False
        job = row.value
        ident = job["id"]
        row.value = {**job, "status": "running"}
        db.commit()

        def report(checked, total):
            progress[ident] = {"checked": checked, "total": total}

        def finish(count):
            # Saved in the same transaction as the imported documents and jobs.
            row.value = {**job, "status": "complete", "count": count}

        try:
            user = db.get(User, job["user_id"])
            if not user or not user.active or user.role != "admin":
                raise HTTPException(403, "دسترسی مدیر برای ورود بسته لازم است.")
            cfg = config(db, True)
            if job["paths"] != [cfg["bundle_path"], settings.assets_path, settings.qdrant_manifest]:
                raise HTTPException(409, "مسیر بسته تغییر کرده است. ورود بسته را دوباره آغاز کنید.")
            import_bundle(ImportBody(kb_id=job["kb_id"], refresh=job["refresh"]), user, db,
                          cfg=cfg, report=report, finish=finish)
        except Exception as error:
            db.rollback()
            detail = error.detail if isinstance(error, HTTPException) else "ورود بسته انجام نشد. گزارش سرور را بررسی کنید."
            if not isinstance(error, HTTPException):
                logging.exception("Bundle import failed")
            row.value = {**job, "status": "error", "error": detail}
            db.commit()
        finally:
            progress.pop(ident, None)
    return True
