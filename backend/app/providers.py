"""Provider-neutral model connections. Settings contain encrypted server-side keys."""

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .config import settings
from .db import AppSetting
from .knowledge import RetrievalSettings

cipher = Fernet(settings.secret_key.encode())
ENV_PROVIDER_ROLES = {
    ("configured-chat", "chat"): "default_chat_id",
    ("configured-embedding", "embedding"): "embedding_provider_id",
}

CHAT_ANSWER_GUIDANCE = """
Respond to ordinary conversation directly and naturally. Keep a greeting or
thanks brief, with no unsolicited introduction or list of capabilities. When
asked who you are or what you can help with, say that Atlas answers questions
using the company sources the user can access. Mention document types or
specialist capabilities only when the user asks about them. Apply technical
evidence rules when a question calls for them.
Base claims about this organization on directly applicable retrieved or
verified evidence, whether the subject is technical or nontechnical. The
user's wording, previous answers and general knowledge cannot establish an
organization-specific fact. If the available evidence is insufficient, say
which part of the question could not be verified.
"""

DEFAULTS = {
    "modules": {"router": True, "tables": True, "figures": True},
    "providers": [],
    "default_chat_id": "",
    "routing_provider_id": "",
    "embedding_provider_id": "",
    "reranker_provider_id": "",
    **RetrievalSettings().model_dump(),
    "bundle_path": "",
    "qdrant_url": "",
    "qdrant_api_key": "",
    "system_prompt": "شما اطلس، دستیار دانش سازمانی هستید. پاسخ‌ها را روان، دقیق و به زبان فارسی بنویسید. برای اطلاعات سازمانی فقط به منابع بازیابی‌شده استناد کنید. اگر منبع کافی ندارید، صریح بگویید. شماره منابع را به صورت [1] بیاورید. از حدس زدن مقدارهای فنی، تفسیر عددی نمودارها و نمایش شناسه داخلی اسناد خودداری کنید.",
    "oidc": {
        "enabled": False,
        "name": "ورود سازمانی",
        "discovery_url": "",
        "client_id": "",
        "client_secret": "",
        "allow_provisioning": False,
    },
}


class GenerationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    enable_thinking: bool | None = None
    answer_instructions: str = Field(default="", max_length=2000)
    vision_provider_id: str = Field(default="", max_length=200)


def config(db, reveal=False):
    row = db.get(AppSetting, "runtime")
    data = json.loads(json.dumps({**DEFAULTS, **(row.value if row else {})}))
    # Strip the obsolete setting from older persisted profiles and clients.
    data.pop("agent_engine", None)
    if row and "candidate_k" not in row.value:
        data["candidate_k"] = min(200, data["top_k"] * 4)
    # Existing saved profiles win. Preconfigure a new installation only.
    if not row:
        for provider in [
            {"id": "configured-chat", "name": "Configured LLM", "kind": "chat",
             "base_url": settings.llm_base_url, "model": settings.llm_model},
            {"id": "configured-embedding", "name": "Qwen embedding", "kind": "embedding",
             "base_url": settings.embedding_base_url, "model": settings.embedding_model},
        ]:
            if provider["base_url"].strip() and provider["model"].strip():
                data["providers"].append(provider)
                data[ENV_PROVIDER_ROLES[provider["id"], provider["kind"]]] = provider["id"]
    for p in data["providers"]:
        p.pop("agent_engine", None)
        saved = p.pop("encrypted_key", "")
        p["has_key"] = bool(saved)
        if reveal:
            p["api_key"] = cipher.decrypt(saved.encode()).decode() if saved else ""
        env_key = (settings.llm_api_key if p["id"] == "configured-chat"
                   and p["base_url"] == settings.llm_base_url else
                   settings.embedding_api_key if p["id"] == "configured-embedding"
                   and p["base_url"] == settings.embedding_base_url else "")
        if not saved and env_key:
            p["has_key"] = True
            if reveal:
                p["api_key"] = env_key
    for obj, key in [(data, "qdrant_api_key"), (data["oidc"], "client_secret")]:
        saved = obj.get(key, "")
        obj["has_" + key] = bool(saved)
        obj[key] = cipher.decrypt(saved.encode()).decode() if reveal and saved else ""
    for key in ("bundle_path", "qdrant_url"):
        if not data.get(key):
            data[key] = getattr(settings, key)
    for key in ("bundle_path", "qdrant_url"):
        if getattr(settings, key):
            data[key] = getattr(settings, key)
    # Deployment-owned protection; saved UI settings cannot enable writes.
    data["qdrant_read_only"] = settings.qdrant_read_only
    if not data["qdrant_api_key"] and settings.qdrant_api_key:
        data["has_qdrant_api_key"] = True
        if reveal:
            data["qdrant_api_key"] = settings.qdrant_api_key
    return data


def validate_url(value, https_only=False):
    p = urlparse(value)
    if (
        p.scheme not in ({"https"} if https_only else {"http", "https"})
        or not p.hostname
        or p.username
        or p.password
        or p.fragment
        or p.query
    ):
        raise HTTPException(
            422, "نشانی سرویس باید یک URL معتبر بدون اطلاعات ورود باشد."
        )
    return value.rstrip("/")


def save_config(db, incoming):
    old = db.get(AppSetting, "runtime")
    previous = old.value if old else {}
    data = {**DEFAULTS, **incoming}
    data.pop("agent_engine", None)
    try:
        options = RetrievalSettings.model_validate(
            {key: data[key] for key in RetrievalSettings.model_fields}
        )
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    data.update(options.model_dump())
    if set(data["modules"]) != {"router", "tables", "figures"} or any(
        type(v) is not bool for v in data["modules"].values()
    ):
        raise HTTPException(422, "تنظیمات ماژول‌ها معتبر نیست.")
    providers = data.get("providers", [])
    if not isinstance(providers, list) or len(providers) > 30:
        raise HTTPException(422, "فهرست سرویس‌ها معتبر نیست.")
    ids = set()
    saved_profiles = []
    for p in providers:
        if (
            not p.get("id")
            or p["id"] in ids
            or p.get("kind") not in {"chat", "routing", "embedding", "reranker"}
        ):
            raise HTTPException(422, "شناسه یا نوع سرویس معتبر نیست.")
        ids.add(p["id"])
        prior = next(
            (q for q in previous.get("providers", []) if q["id"] == p["id"]), {}
        )
        role = ENV_PROVIDER_ROLES.get((p["id"], p["kind"]))
        # A form opened before the fix may still submit generated blank profiles.
        if (
            role
            and "enabled" not in p
            and not p.get("api_key")
            and (not (p.get("base_url") or "").strip() or not (p.get("model") or "").strip())
            and not prior
        ):
            if data.get(role) == p["id"]:
                data[role] = ""
            continue
        p["base_url"] = validate_url(p["base_url"])
        if not p.get("model") or len(p["model"]) > 200:
            raise HTTPException(422, "نام مدل را مشخص کنید.")
        p.pop("agent_engine", None)
        if p["kind"] == "chat":
            if "generation" in p:
                try:
                    generation = GenerationSettings.model_validate(p.pop("generation")).model_dump(
                        exclude_none=True, exclude_defaults=True,
                    )
                except ValidationError as exc:
                    raise HTTPException(422, "مقادیر تنظیمات تولید پاسخ معتبر نیستند.") from exc
                if generation:
                    p["generation"] = generation
        else:
            p.pop("generation", None)
        key = p.pop("api_key", "")
        p.pop("has_key", None)
        p["encrypted_key"] = (
            cipher.encrypt(key.encode()).decode()
            if key
            else ("" if p.pop("clear_key", False) else prior.get("encrypted_key", ""))
        )
        saved_profiles.append(p)
    data["providers"] = providers = saved_profiles
    chat_ids = {p["id"] for p in providers if p["kind"] == "chat"}
    for p in providers:
        vision_id = p.get("generation", {}).get("vision_provider_id")
        if vision_id and (vision_id == p["id"] or vision_id not in chat_ids):
            raise HTTPException(422, "برای خواندن تصاویر، یک اتصال گفت‌وگوی دیگر انتخاب کنید.")
    for field, kind in [
        ("default_chat_id", "chat"),
        ("routing_provider_id", "routing"),
        ("embedding_provider_id", "embedding"),
        ("reranker_provider_id", "reranker"),
    ]:
        if data.get(field) and not any(
            p["id"] == data[field] and p["kind"] == kind for p in providers
        ):
            raise HTTPException(422, "مدل انتخاب‌شده با نوع سرویس همخوانی ندارد.")
    if data.get("qdrant_url"):
        data["qdrant_url"] = validate_url(data["qdrant_url"])
    if data["oidc"].get("enabled"):
        validate_url(data["oidc"]["discovery_url"], https_only=True)
        if not data["oidc"].get("client_id"):
            raise HTTPException(422, "شناسه برنامه ورود سازمانی لازم است.")
    for obj, key, prev in [
        (data, "qdrant_api_key", previous),
        (data["oidc"], "client_secret", previous.get("oidc", {})),
    ]:
        obj.pop("has_" + key, None)
        value = obj.get(key, "")
        obj[key] = (
            cipher.encrypt(value.encode()).decode() if value else prev.get(key, "")
        )
    row = old or AppSetting(key="runtime")
    row.value = data
    db.add(row)
    db.commit()
    return config(db)


def pick(cfg, key="default_chat_id", explicit=None):
    ident = explicit or cfg.get(key)
    return next(
        (p for p in cfg["providers"] if p["id"] == ident and p.get("enabled", True)),
        None,
    )


def headers(p):
    return {"Authorization": "Bearer " + p["api_key"]} if p.get("api_key") else {}


def qdrant_uses_environment(url):
    target = urlparse(url)
    return target.scheme != "http" or target.hostname not in {"127.0.0.1", "::1", "localhost"}


class ProviderError(Exception):
    pass


class TransientProviderError(ProviderError):
    """The provider or its gateway is temporarily unavailable."""


def provider_http_error(status_code, message):
    error = TransientProviderError if status_code in (502, 503, 504) else ProviderError
    return error(message)


async def retry_transient_provider(call):
    try:
        return await call()
    except (TransientProviderError, httpx.TransportError):
        return await call()


class OutputLengthLimit(ProviderError):
    """The provider explicitly ended generation at its output token limit."""


def json_object(text):
    if not isinstance(text, str):
        raise ValueError("Expected JSON text")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


async def structured_completion(call, provider, messages, *, validate=json_object, max_tokens=1600):
    """Repair a malformed task response once; transport errors retain their normal handling."""
    raw = await call(provider, messages, json_mode=True, max_tokens=max_tokens)
    try:
        return validate(raw)
    except (ValueError, TypeError, KeyError) as error:
        logging.getLogger(__name__).info("Retrying invalid structured model response (%s)", type(error).__name__)
    raw = await call(provider, messages + [
        {"role": "assistant", "content": raw[:8000] if isinstance(raw, str) else ""},
        {"role": "user", "content": (
            "The preceding response failed JSON or schema validation. Follow the original "
            "schema and allowed choices exactly. Return only the corrected JSON object."
        )},
    ], json_mode=True, max_tokens=max_tokens)
    return validate(raw)


async def complete(provider, messages, *, max_tokens=1600, json_mode=False):
    body = dict(
        model=provider["model"],
        messages=messages,
        stream=False,
        temperature=0,
        max_tokens=max_tokens,
    )
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    message, finish_reason = await _complete_message(provider, body)
    if not message.get("content") and finish_reason == "length":
        raise OutputLengthLimit("مدل پیش از تولید پاسخ به سقف طول رسید.")
    return message.get("content") or ""


async def complete_with_tools(provider, messages, tools, *, tool_choice="auto"):
    body = dict(model=provider["model"], messages=messages, stream=False)
    apply_generation_overrides(provider, body)
    if tools:
        body.update(tools=tools, tool_choice=tool_choice)
    message, finish_reason = await _complete_message(provider, body, tool_request=bool(tools))
    if finish_reason == "length":
        raise OutputLengthLimit("پاسخ مدل پیش از پایان به سقف طول رسید.")
    calls = message.get("tool_calls")
    if calls is None:
        calls = []
    content = message.get("content")
    if not isinstance(calls, list) or (content is not None and not isinstance(content, str)):
        raise ProviderError("پاسخ مدل در حالت فراخوانی بومی ابزارها معتبر نیست.")
    ids = set()
    for call in calls:
        if not isinstance(call, dict) or call.get("type") != "function":
            raise ProviderError("مدل یک فراخوانی ابزار نامعتبر فرستاد.")
        ident, function = call.get("id"), call.get("function")
        if (not isinstance(ident, str) or not ident or ident in ids
                or not isinstance(function, dict) or not isinstance(function.get("name"), str)
                or not isinstance(function.get("arguments"), str)):
            raise ProviderError("مدل یک فراخوانی ابزار نامعتبر فرستاد.")
        ids.add(ident)
    if message.get("function_call") or (finish_reason == "tool_calls" and not calls):
        raise ProviderError("سرویس مدل فراخوانی بومی ابزار را کامل برنگرداند.")
    result = {"role": "assistant", "content": content}
    if calls:
        result["tool_calls"] = calls
        for key in ("reasoning_content", "reasoning"):
            if isinstance(message.get(key), str):
                result[key] = message[key]
    return result


def apply_generation_overrides(provider, body):
    generation = provider.get("generation", {})
    for field, key in (("temperature", "temperature"), ("top_p", "top_p"), ("max_output_tokens", "max_tokens")):
        if (value := generation.get(field)) is not None:
            body[key] = value


def apply_thinking(provider, body):
    thinking = provider.get("generation", {}).get("enable_thinking")
    if thinking is not None:
        body["chat_template_kwargs"] = {"enable_thinking": thinking}


async def _complete_message(provider, body, *, tool_request=False):
    apply_thinking(provider, body)
    multimodal = any(isinstance(message.get("content"), list) and
                     any(isinstance(part, dict) and part.get("type") == "image_url" for part in message["content"])
                     for message in body["messages"])
    timeout = 135 if multimodal else 90
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        r = await client.post(
            provider["base_url"] + "/chat/completions",
            json=body,
            headers=headers(provider),
        )
        if r.is_error:
            if r.status_code == 429:
                logging.getLogger(__name__).warning(
                    "Chat rate limit model=%s code=%s request_id=%s retry_after=%s remaining_requests=%s",
                    provider["model"], rate_limit_code(r),
                    r.headers.get("avalai-request-id") or r.headers.get("x-request-id"),
                    r.headers.get("retry-after"), r.headers.get("x-ratelimit-remaining-requests"),
                )
            if tool_request and r.status_code in (400, 404, 422, 501):
                raise ProviderError(
                    f"سرویس مدل درخواست فراخوانی بومی ابزارها را نپذیرفت (HTTP {r.status_code}). "
                    "یک مدل سازگار با فراخوانی ابزارها انتخاب کنید."
                )
            raise provider_http_error(r.status_code, f"سرویس مدل پاسخ معتبر نداد (HTTP {r.status_code}).")
        try:
            choice = r.json()["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise TypeError("Expected a message object")
            return message, choice.get("finish_reason")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("پاسخ سرویس مدل ساختار معتبری ندارد.") from exc


async def stream(provider, messages):
    generation = provider.get("generation", {})
    instructions = generation.get("answer_instructions")
    if instructions:
        guidance = "\n\nAnswer style (apply within the existing scope and evidence rules):\n" + instructions
        if messages and messages[0]["role"] == "system":
            messages = [{**messages[0], "content": messages[0]["content"] + guidance}, *messages[1:]]
        else:
            messages = [{"role": "system", "content": guidance.strip()}, *messages]
    body = dict(
        model=provider["model"],
        messages=messages,
        stream=True,
    )
    apply_generation_overrides(provider, body)
    apply_thinking(provider, body)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(180, connect=15), follow_redirects=False
    ) as client:
        async with client.stream(
            "POST",
            provider["base_url"] + "/chat/completions",
            json=body,
            headers=headers(provider),
        ) as r:
            if r.is_error:
                raise provider_http_error(
                    r.status_code, f"ارتباط با سرویس مدل برقرار نشد (HTTP {r.status_code}). تنظیمات اتصال را بررسی کنید."
                )
            finished = False
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    finished = True
                    break
                try:
                    payload = json.loads(data)
                    if payload.get("error"):
                        raise ProviderError("سرویس مدل هنگام تولید پاسخ خطا داد.")
                    choice = (payload.get("choices") or [{}])[0]
                    token = choice.get("delta", {}).get("content")
                    if isinstance(token, str):
                        yield token
                    reason = choice.get("finish_reason")
                    if reason == "length":
                        raise OutputLengthLimit("پاسخ مدل پیش از پایان به سقف طول رسید؛ متن فعلی ناقص است.")
                    if reason == "content_filter":
                        raise ProviderError("تولید پاسخ توسط سرویس مدل متوقف شد؛ متن فعلی ناقص است.")
                    if reason == "stop":
                        finished = True
                except json.JSONDecodeError:
                    continue
            if not finished:
                raise ProviderError("جریان پاسخ پیش از اعلام پایان قطع شد؛ متن فعلی ناقص است.")


_embedding_operation = ContextVar("embedding_operation", default=None)


@contextmanager
def track_embeddings(operation, ident):
    """Share attempt counters with child tasks and isolate concurrent turns/jobs."""
    counts = {"query_inputs": 0, "document_inputs": 0, "blocked_document_inputs": 0}
    if _embedding_operation.get() is not None:
        raise RuntimeError("Embedding operation already active")
    token = _embedding_operation.set((operation, ident, counts))
    try:
        yield counts
    finally:
        _embedding_operation.reset(token)
        logging.getLogger("atlas.embeddings").info(
            "Embedding usage operation=%s id=%s query_inputs=%d document_inputs=%d blocked_document_inputs=%d",
            operation, ident, counts["query_inputs"], counts["document_inputs"], counts["blocked_document_inputs"],
        )


def native_embedding_query(provider, query):
    model = provider["model"].casefold().rsplit("/", 1)[-1]
    if (model in {"gemini-embedding-2", "gemini-embedding-2-preview"}
            and "embedding_query_prefix" not in settings.model_fields_set):
        return f"task: question answering | query: {query}"
    return settings.embedding_query_prefix + query


def rate_limit_code(response):
    try:
        error = response.json()["error"]
        return next((error[key] for key in ("code", "type")
                     if isinstance(error.get(key), str) and re.fullmatch(r"[\w-]{1,80}", error[key])), "unknown")
    except (AttributeError, KeyError, TypeError, ValueError):
        return "unknown"


def embedding_retry_delay(response):
    if rate_limit_code(response) in {"insufficient_quota", "quota_exceeded", "insufficient_credit"}:
        return None
    retry_after = response.headers.get("retry-after", "").strip()
    reset = response.headers.get("x-ratelimit-reset-requests", "").strip()
    if re.fullmatch(r"\d{1,8}(?:\.\d{1,3})?", retry_after):
        seconds = float(retry_after)
    elif retry_after:
        try:
            seconds = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = 60
    elif re.fullmatch(r"\d{1,8}(?:\.\d{1,3})?s?", reset):
        seconds = float(reset.rstrip("s"))
    else:
        seconds = 60
    return max(1, seconds) if seconds <= 120 else None


async def embed(provider, texts, *, purpose="query"):
    active = _embedding_operation.get()
    if purpose == "document" and (active is None or active[0] != "import"):
        if active:
            active[2]["blocked_document_inputs"] += len(texts)
        logging.getLogger("atlas.embeddings").error(
            "Blocked document embedding outside import, operation=%s id=%s inputs=%d",
            active[0] if active else "unscoped", active[1] if active else "-", len(texts),
        )
        raise ProviderError("Document embedding requires an active import job")
    if purpose not in {"query", "document"} or (purpose == "query" and len(texts) != 1):
        raise ValueError("A query embedding requires one search input")
    async with httpx.AsyncClient(timeout=120, follow_redirects=False) as client:
        for attempt in range(3):
            if active:
                active[2][purpose + "_inputs"] += len(texts)
            r = await client.post(
                provider["base_url"] + "/embeddings",
                json={"model": provider["model"], "input": texts},
                headers=headers(provider),
            )
            if purpose != "document" or r.status_code != 429 or attempt == 2:
                break
            delay = embedding_retry_delay(r)
            if delay is None:
                break
            logging.getLogger(__name__).info("Waiting %.1fs to retry a rate-limited document embedding", delay)
            await asyncio.sleep(delay)
        if r.is_error:
            raise ProviderError(f"سرویس بردارسازی خطا داد (HTTP {r.status_code}).")
        rows = sorted(r.json()["data"], key=lambda x: x["index"])
        if len(rows) != len(texts):
            raise ProviderError("تعداد بردارهای برگشتی معتبر نیست.")
        return [x["embedding"] for x in rows]
