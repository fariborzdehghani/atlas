import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session as DBSession
from sqlalchemy.orm import defer

from .config import settings
from .db import AppSetting, Document, KnowledgeBase, Session, User, get_db, now

hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_dummy_hash = hasher.hash(secrets.token_urlsafe(24))
_attempts = defaultdict(deque)


def password_hash(value, minimum=12):
    if len(value) < minimum or len(value) > 256:
        raise HTTPException(422, "گذرواژه باید بین ۱۲ تا ۲۵۶ نویسه باشد.")
    return hasher.hash(value)


def check_password(value, hashed):
    try:
        return hasher.verify(hashed or _dummy_hash, value)
    except (VerificationError, InvalidHashError):
        return False


def rate_limit(key, limit=10):
    tick = time.monotonic()
    bucket = _attempts[key]
    while bucket and bucket[0] < tick - 300:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            429, "تلاش‌های زیادی انجام شده است؛ چند دقیقه دیگر دوباره امتحان کنید."
        )
    bucket.append(tick)
    if len(_attempts) > 10000:
        for k in list(_attempts):
            if not _attempts[k] or _attempts[k][-1] < tick - 300:
                _attempts.pop(k, None)


def open_session(db, user, response):
    token, csrf = secrets.token_urlsafe(40), secrets.token_urlsafe(32)
    db.add(
        Session(
            id=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user.id,
            csrf=csrf,
            expires_at=now() + timedelta(days=settings.session_days),
        )
    )
    db.commit()
    response.set_cookie(
        "atlas_session",
        token,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=settings.session_days * 86400,
        path=settings.cookie_path,
    )
    return csrf


def current_user(request: Request, db: DBSession = Depends(get_db)):
    token = request.cookies.get("atlas_session", "")
    session = (
        db.get(Session, hashlib.sha256(token.encode()).hexdigest()) if token else None
    )
    expiry = session.expires_at.replace(tzinfo=timezone.utc) if session else now()
    user = db.get(User, session.user_id) if session and expiry > now() else None
    if not user or not user.active:
        raise HTTPException(401, "برای ادامه وارد حساب کاربری شوید.")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        csrf = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(csrf, session.csrf):
            raise HTTPException(403, "درخواست معتبر نیست. صفحه را تازه کنید.")
    request.state.session = session
    return user


def admin(user=Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(403, "این بخش مخصوص مدیر سامانه است.")
    return user


def editor(user=Depends(current_user)):
    if user.role not in {"admin", "editor"}:
        raise HTTPException(403, "اجازه مدیریت اسناد را ندارید.")
    return user


def accessible_kb(user, kb):
    if kb.owner_id:
        return user.id == kb.owner_id or user.role == "admin"
    return (
        user.role == "admin" or not kb.groups or bool(set(user.groups) & set(kb.groups))
    )


def user_json(user):
    return {
        k: getattr(user, k)
        for k in [
            "id",
            "username",
            "email",
            "name",
            "role",
            "active",
            "groups",
            "created_at",
        ]
    }


def archived_companion_ids(db):
    archive = db.get(AppSetting, "v5-archived-companions", populate_existing=True)
    return set(archive.value.get("library_ids", [])) if archive else set()


def readable_documents_query(db, user, kb_ids=None, *, include_archived=False):
    user = db.get(User, user.id, populate_existing=True)
    if not user or not user.active:
        return None
    archived = archived_companion_ids(db) if kb_ids is None and not include_archived else set()
    kbs = [
        kb.id
        for kb in db.scalars(select(KnowledgeBase).execution_options(populate_existing=True))
        if kb.id not in archived and accessible_kb(user, kb) and (kb_ids is None or kb.id in kb_ids)
    ]
    if not kbs:
        return None
    return select(Document).where(Document.kb_id.in_(kbs), Document.status == "ready")


def documents_for(db, user, kb_ids=None, *, document_ids=None, source_document_id=None):
    statement = readable_documents_query(db, user, kb_ids, include_archived=document_ids is not None)
    if statement is None or (document_ids is not None and not document_ids):
        return []
    statement = statement.execution_options(populate_existing=True).options(defer(Document.content))
    if document_ids is not None:
        statement = statement.where(Document.id.in_(document_ids))
    if source_document_id is not None and db.bind.dialect.name == "postgresql":
        source_docs = cast(Document.attributes["catalog_entry"]["document_ids"], JSONB)
        statement = statement.where(source_docs.contains([source_document_id]))
    return list(db.scalars(statement))
