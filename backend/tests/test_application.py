import asyncio, json, io
from unittest.mock import patch, AsyncMock
import pytest
from sqlalchemy import select
from app.db import DB, User, Document, Chunk, KnowledgeBase, Session, Message
from app.providers import config, save_config, DEFAULTS, cipher
from app.ingestion import process_one
from app.retrieval import table_value, catalog_for, asset_owner
from tests.retrieval_scenario import search_scoped_passages
from app.auth import password_hash


def create_kb(client, name="راهنمای تجهیزات دوار", groups=None):
    r = client.post("/api/knowledge", json={"name": name, "groups": groups or []})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def upload(client, kb, text="مشخصات پمپ P-5010 و راهنمای نگهداری آب‌بند", **kwargs):
    # Routing tests model source-backed classification separately from the upload API.
    equipment = kwargs.pop("equipment", "P-5010")
    catalog = {
        "site": kwargs.pop("site", "S1"),
        "domain": kwargs.pop("domain", "technical"),
        "category": kwargs.pop("category", "pumps"),
        "equipment_tags": [tag.strip() for tag in equipment.split(",") if tag.strip()],
        "document_scope": kwargs.pop("applicability", "site-specific"),
    }
    fields = {
        "kb_id": kb,
        "title": "راهنمای پمپ P-5010",
        **kwargs,
    }
    r = client.post(
        "/api/documents",
        data=fields,
        files={"file": ("maintenance.md", text.encode(), "text/markdown")},
    )
    assert r.status_code == 200, r.text
    ident = r.json()["id"]
    with DB() as db:
        doc = db.get(Document, ident)
        doc.attributes = {**doc.attributes, "catalog_entry": catalog}
        db.commit()
    asyncio.run(process_one())
    return ident


def provider_config(client):
    cfg = client.get("/api/admin/settings").json()
    cfg["providers"] = [
        {
            "id": "plant-chat",
            "name": "مدل سازمانی",
            "kind": "chat",
            "base_url": "http://model.internal/v1",
            "model": "gemma",
            "api_key": "private-fixture-key",
            "enabled": True,
        }
    ]
    cfg["default_chat_id"] = "plant-chat"
    cfg["embedding_provider_id"] = ""
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    return cfg


def test_no_anonymous_access_or_cross_origin_login(client):
    for path in [
        "/api/admin/settings",
        "/api/documents",
        "/api/conversations",
        "/api/knowledge",
    ]:
        assert client.get(path).status_code == 401
    assert (
        client.post(
            "/api/auth/login",
            headers={"Origin": "https://evil.example"},
            json={"username": "x", "password": "x"},
        ).status_code
        == 403
    )
    assert client.get("/api/public/branding").json()["name"] == "اطلس"


def test_csrf_and_password_session_revocation(admin_client):
    c = admin_client
    new_password = "گ" * 300
    assert (
        c.post(
            "/api/knowledge",
            headers={"X-CSRF-Token": "wrong"},
            json={"name": "مستندات"},
        ).status_code
        == 403
    )
    assert (
        c.post(
            "/api/auth/password",
            json={
                "current": "An-integration-passphrase-2026",
                "password": new_password,
            },
        ).status_code
        == 200
    )
    assert c.get("/api/auth/me").status_code == 401
    assert c.post("/api/auth/login", json={
        "username": "admin", "password": new_password,
    }).status_code == 200


def test_last_admin_guard_and_roles(admin_client):
    c = admin_client
    me = c.get("/api/auth/me").json()["user"]
    assert (
        c.patch("/api/admin/users/" + me["id"], json={"active": False}).status_code
        == 400
    )
    user = c.post(
        "/api/admin/users",
        json={
            "name": "کارشناس تعمیرات",
            "username": "engineer",
            "password": "Maintenance-team-passphrase",
        },
    ).json()
    assert user["role"] == "user"
    assert user["username"] == "engineer"
    assert "email" not in user

    from app.db import DB, User

    with DB() as db:
        db.get(User, user["id"]).email = "engineer@atlas.test"
        db.commit()

    assert c.post("/api/auth/logout").status_code == 200
    assert c.post("/api/auth/login", json={
        "username": "engineer@atlas.test", "password": "Maintenance-team-passphrase",
    }).status_code == 401
    r = c.post(
        "/api/auth/login",
        json={"username": " Engineer ", "password": "Maintenance-team-passphrase"},
    )
    assert r.status_code == 200
    c.headers["X-CSRF-Token"] = r.json()["csrf"]
    assert c.get("/api/admin/settings").status_code == 403
    assert c.post("/api/knowledge", json={"name": "دانش"}).status_code == 403


def test_group_revocation_blocks_source_and_assets(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.modules.router.pick",
        lambda *args: {
            "id": "route",
            "base_url": "http://route.invalid",
            "model": "route",
        },
    )
    monkeypatch.setattr(
        "app.modules.router.complete",
        AsyncMock(
            return_value=json.dumps(
                dict(
                    domain="technical",
                    equipment=["P-5010"],
                    sites=["S1"],
                    categories=["pumps"],
                    scope="equipment",
                    context_action="replace",
                    assets_required=False,
                )
            )
        ),
    )
    c = admin_client
    group = c.post("/api/admin/groups", json={"name": "تعمیرات"}).json()["id"]
    kb = create_kb(c, groups=[group])
    doc = upload(c, kb)
    user = c.post(
        "/api/admin/users",
        json={
            "name": "کارشناس",
            "username": "staff",
            "password": "Staff-access-passphrase",
            "groups": [group],
        },
    ).json()
    with DB() as db:
        staff = db.get(User, user["id"])
        cfg = config(db, True)
        assert (
            len(
                asyncio.run(
                    search_scoped_passages(
                        db,
                        staff,
                        cfg,
                        [{"role": "user", "content": "مشخصات پمپ P-5010 در سایت اول"}],
                    )
                )[0]
            )
            > 0
        )
        staff.groups = []
        db.commit()
        assert (
            asyncio.run(
                search_scoped_passages(
                    db, staff, cfg, [{"role": "user", "content": "مشخصات پمپ P-5010"}]
                )
            )[0]
            == []
        )
    c.post("/api/auth/logout")
    login = c.post(
        "/api/auth/login",
        json={"username": user["username"], "password": "Staff-access-passphrase"},
    ).json()
    c.headers["X-CSRF-Token"] = login["csrf"]
    assert c.get("/api/documents/" + doc + "/file").status_code == 404


def test_native_csv_exact_strings_and_ambiguity(admin_client):
    c = admin_client
    kb = create_kb(c)
    r = c.post(
        "/api/documents",
        data={"kb_id": kb, "title": "مشخصات آب‌بند", "category": "general"},
        files={
            "file": (
                "seal.csv",
                "Tag,Pressure,Unit\nP-5010,001.20,bar\nP-5010,2.0,bar\n".encode(),
                "text/csv",
            )
        },
    )
    assert r.status_code == 200
    asyncio.run(process_one())
    doc = r.json()["id"]
    result = c.post(
        "/api/assets/" + doc + "/value", json={"column": "Pressure", "row_index": 0}
    )
    assert result.json()["value"] == "001.20"
    assert (
        c.post(
            "/api/assets/" + doc + "/value",
            json={"column": "Pressure", "row_column": "Tag", "row_value": "P-5010"},
        ).status_code
        == 422
    )
    assert (
        c.post(
            "/api/assets/" + doc + "/value",
            json={"column": "Pressure", "row_index": -1},
        ).status_code
        == 422
    )


@pytest.mark.parametrize("module", ["router", "tables", "figures"])
def test_independent_module_switches_persist(admin_client, module):
    c = admin_client
    cfg = c.get("/api/admin/settings").json()
    cfg["modules"][module] = False
    assert c.put("/api/admin/settings", json=cfg).status_code == 200
    actual = c.get("/api/models").json()["modules"]
    assert actual[module] is False
    assert all(v for k, v in actual.items() if k != module)


def test_table_disable_blocks_existing_assets(admin_client):
    c = admin_client
    kb = create_kb(c)
    r = c.post(
        "/api/documents",
        data={"kb_id": kb},
        files={"file": ("values.csv", b"Tag,Value\nP-5010,1.20\n", "text/csv")},
    )
    asyncio.run(process_one())
    ident = r.json()["id"]
    cfg = c.get("/api/admin/settings").json()
    cfg["modules"]["tables"] = False
    c.put("/api/admin/settings", json=cfg)
    assert c.get("/api/assets/" + ident + "/table").status_code == 404


def test_provider_secrets_encrypted_and_retained(admin_client):
    c = admin_client
    provider_config(c)
    public = c.get("/api/admin/settings")
    assert "private-fixture-key" not in public.text
    assert public.json()["providers"][0]["has_key"] is True
    assert c.put("/api/admin/settings", json=public.json()).status_code == 200
    with DB() as db:
        assert config(db, True)["providers"][0]["api_key"] == "private-fixture-key"


def test_stream_persistence_and_ownership(admin_client, monkeypatch):
    from datetime import datetime, timezone
    stamp = datetime(2026, 11, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(Message.__table__.c.created_at.default, "arg", lambda context: stamp)
    monkeypatch.setattr("app.main.now", lambda: stamp)
    c = admin_client
    provider_config(c)
    conversation = c.post("/api/conversations", json={}).json()["id"]

    async def fake(provider, messages):
        for token in ["سلام، ", "چطور کمک کنم؟"]:
            yield token

    monkeypatch.setattr("app.native_agent.complete", AsyncMock(
        return_value='{"knowledge_needed":false,"intent":"conversation"}',
    ))
    with patch("app.main.stream", fake):
        r = c.post(
            "/api/conversations/" + conversation + "/messages",
            json={"message": "حالت چطوره؟", "knowledge": False},
        )
    assert r.status_code == 200 and "event: token" in r.text and "event: done" in r.text
    messages = c.get("/api/conversations/" + conversation).json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[-1]["content"] == "سلام، چطور کمک کنم؟"
    assert (
        c.post(
            "/api/conversations/" + conversation + "/messages",
            json={"message": "hello", "model_id": "missing"},
        ).status_code
        == 409
    )


@pytest.mark.parametrize("greeting,reply", [
    ("Hi!", "Hi! How can I help?"),
    ("سلام؟", "سلام! چطور می‌توانم کمک کنم؟"),
])
def test_standalone_greeting_skips_knowledge_and_model(admin_client, monkeypatch, greeting, reply):
    provider_config(admin_client)

    def unexpected_call(*args, **kwargs):
        pytest.fail("A standalone greeting should not call retrieval or a model")

    for name in ("native_agent_research", "stream"):
        monkeypatch.setattr(f"app.main.{name}", unexpected_call)
    ident = admin_client.post("/api/conversations", json={}).json()["id"]
    path = f"/api/conversations/{ident}"
    response = admin_client.post(f"{path}/messages", json={"message": greeting})
    assert "event: done" in response.text and reply in response.text
    answer = admin_client.get(path).json()["messages"][-1]
    assert answer["content"] == reply
    assert answer["attributes"]["status"] == "complete"
    assert answer["attributes"]["sources"] == []


def test_greeting_with_company_question_still_requires_evidence(admin_client, monkeypatch):
    from app.retrieval import NO_COMPANY_EVIDENCE

    provider_config(admin_client)
    questions = []

    async def research(db, user, cfg, provider, conversation, *, knowledge, **kwargs):
        assert knowledge
        questions.append(conversation[-1]["content"])
        yield "result", {"sources": [], "scope": {"domain": "nontechnical"}, "routing_mode": "semantic-v5",
                         "assets": [], "evidence": {}, "limitations": ["incomplete evidence"], "complete": False}

    monkeypatch.setattr("app.main.native_agent_research", research)

    def unexpected_answer(*args, **kwargs):
        pytest.fail("The company policy could not be verified")

    monkeypatch.setattr("app.main.stream", unexpected_answer)
    ident = admin_client.post("/api/conversations", json={}).json()["id"]
    question = "Hi, what is our leave policy?"
    response = admin_client.post(f"/api/conversations/{ident}/messages", json={"message": question})
    assert questions == [question]
    assert "event: done" in response.text and NO_COMPANY_EVIDENCE in response.text


def test_upload_path_and_scanned_pdf_failure(admin_client):
    c = admin_client
    kb = create_kb(c)
    assert (
        c.post(
            "/api/documents",
            data={"kb_id": kb},
            files={"file": ("../payload.html", b"<script>bad</script>", "text/html")},
        ).status_code
        == 422
    )
    doc = upload(c, kb)
    assert c.get("/api/documents/" + doc).json()["status"] == "ready"


def test_branding_updates_public_and_validates_logo(admin_client):
    c = admin_client
    assert (
        c.put(
            "/api/admin/branding", json={"name": "دانش‌یار", "tagline": "همراه متخصصان"}
        ).status_code
        == 200
    )
    assert c.get("/api/public/branding").json()["name"] == "دانش‌یار"
    assert (
        c.post(
            "/api/admin/branding/logo",
            files={"file": ("bad.png", b"not-an-image", "image/png")},
        ).status_code
        == 422
    )
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (20, 20), "blue").save(out, "PNG")
    r = c.post(
        "/api/admin/branding/logo",
        files={"file": ("logo.png", out.getvalue(), "image/png")},
    )
    assert r.status_code == 200 and r.json()["logo_url"]
    response = c.get("/api/public/logo")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    # A second app instance shares PostgreSQL, but not the server's image folder.
    from app.config import settings
    from app.db import AppSetting
    with DB() as db:
        filename = db.get(AppSetting, "branding").value["logo"]
    (settings.data_dir / "branding" / filename).unlink()
    assert c.get("/api/public/logo").content == response.content
    public = c.get("/api/public/branding")
    assert "no-store" in public.headers["cache-control"]
    assert set(public.json()) == {"name", "tagline", "logo_url"}
    assert c.delete("/api/admin/branding/logo").status_code == 200
    assert c.get("/api/public/logo").status_code == 404


def test_legacy_logo_backfill_and_missing_file_response(admin_client):
    from app.branding_assets import share_existing_logo
    from app.config import settings
    from app.db import AppSetting
    from PIL import Image

    filename = "a" * 32 + ".png"
    folder = settings.data_dir / "branding"
    folder.mkdir(exist_ok=True)
    path = folder / filename
    Image.new("RGBA", (24, 24), (20, 30, 60, 255)).save(path, "PNG")
    expected = path.read_bytes()
    with DB() as db:
        db.add(AppSetting(key="branding", value={"logo": filename}))
        db.commit()
        share_existing_logo(db)
    path.unlink()
    assert admin_client.get("/api/public/logo").content == expected
    # A legacy server can replace the metadata; an old payload must not be reused.
    with DB() as db:
        row = db.get(AppSetting, "branding")
        row.value = {"logo": "b" * 32 + ".png"}
        db.commit()
    assert admin_client.get("/api/public/logo").status_code == 404


@pytest.mark.parametrize(
    "question,site",
    [
        ("ظرفیت مخزن TK-4501 چقدره؟", "S1"),
        ("ظرفیت مخزن TK-4501 در سایت ۲ چقدره؟", "S2"),
        ("ظرفیت مخزن TK-4501 در سایت ۹ چقدره؟", "S9"),
    ],
)
@pytest.mark.parametrize("router_enabled", [True, False])
def test_retrieval_site_isolation(admin_client, question, site, router_enabled, monkeypatch):
    monkeypatch.setattr(
        "app.modules.router.pick",
        lambda *args: {
            "id": "route",
            "base_url": "http://route.invalid",
            "model": "route",
        },
    )
    monkeypatch.setattr(
        "app.modules.router.complete",
        AsyncMock(
            return_value=json.dumps(
                dict(
                    domain="technical",
                    equipment=["TK-4501"],
                    sites=["S2"],
                    categories=["tanks"],
                    scope="equipment",
                    context_action="replace",
                    assets_required=False,
                )
            )
        ),
    )
    c = admin_client
    kb = create_kb(c)
    ids = {
        s: upload(c, kb, text=f"Tank TK-4501 capacity sheet for site {s}.",
                  site=s, category="tanks", equipment="TK-4501")
        for s in ["S1", "S2"]
    }
    with DB() as db:
        user = db.scalar(select(User).where(User.role == "admin"))
        cfg = config(db, True)
        cfg["modules"]["router"] = router_enabled
        sources, scope, _, _ = asyncio.run(
            search_scoped_passages(
                db,
                user,
                cfg,
                [{"role": "user", "content": question}],
            )
        )
        assert scope["sites"] == [site]
        if site == "S9":
            assert scope["blocked_scope"] and not sources
        else:
            assert sources and {s["document_id"] for s in sources} == {ids[site]}
            assert scope["constraints"]["sites"]["source"] == ("inferred" if site == "S1" else "explicit")
