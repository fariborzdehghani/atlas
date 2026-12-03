"""Proxy requests are stripped; root_path is application configuration, never a header."""
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles

from app.config import Settings, origin, settings
from app import main


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_configuration(base):
    cfg = Settings(_env_file=None, public_url="https://example.test:8443" + base + "/",
                   base_path=base + "/", NEXT_PUBLIC_BASE_PATH=base)
    assert cfg.base_path == base
    assert cfg.public_url == "https://example.test:8443" + base
    assert cfg.public_origin == "https://example.test:8443"
    assert cfg.cookie_path == base + "/"
    assert cfg.public_path("/login/") == base + "/login/"
    derived = Settings(_env_file=None, public_url=cfg.public_url, base_path=None, NEXT_PUBLIC_BASE_PATH=base)
    assert derived.base_path == base


@pytest.mark.parametrize("url,base", [
    ("https://example.test/app", "/other"), ("https://example.test", "/app"),
    ("https://example.test/a//b", None), ("https://example.test/a/../b", None),
    ("https://user@example.test", None), ("https://example.test/?query=1", None),
    ("ftp://example.test", None), ("https://example.test/%2fapp", None),
])
def test_invalid_configuration(url, base):
    with pytest.raises(ValueError):
        Settings(_env_file=None, public_url=url, base_path=base)


def test_frontend_consistency():
    with pytest.raises(ValueError, match="NEXT_PUBLIC_BASE_PATH"):
        Settings(_env_file=None, public_url="https://example.test/app", base_path="/app", NEXT_PUBLIC_BASE_PATH="/other")


@pytest.mark.parametrize("value,expected", [
    ("https://EXAMPLE.test:443", "https://example.test"),
    ("http://example.test:80", "http://example.test"),
    ("https://example.test:8443", "https://example.test:8443"),
    ("https://[::1]:443", "https://[::1]"),
])
def test_origin_normalization(value, expected):
    assert origin(value) == expected


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_login_csrf_logout_and_origins(client, monkeypatch, base):
    monkeypatch.setattr(settings, "base_path", base)
    # Simulate the trusted proxy stripping exactly the configured prefix.
    client.headers["Origin"] = "http://testserver:80"
    response = client.post("/api/auth/login", json={
        "email": "admin@atlas.test", "password": "An-integration-passphrase-2026"})
    assert response.status_code == 200
    assert "Path=" + base + "/" in response.headers["set-cookie"]
    csrf = response.json()["csrf"]
    token = response.cookies.get("atlas_session")
    # TestClient talks to the internal path, so emulate the proxy's browser cookie.
    client.headers["Cookie"] = "atlas_session=" + token
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 403
    client.headers["X-CSRF-Token"] = csrf
    for bad in ["http://testserver:81", "https://testserver", "http://testserver/app", "null", "http://testserver.evil"]:
        assert client.post("/api/auth/logout", headers={"Origin": bad}).status_code == 403
    response = client.post("/api/auth/logout")
    assert response.status_code == 200
    assert "Path=" + base + "/" in response.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_oidc_urls_and_cookie(client, monkeypatch, base):
    monkeypatch.setattr(settings, "base_path", base)
    monkeypatch.setattr(settings, "public_url", "https://example.test" + base)
    monkeypatch.setattr(main, "config", lambda *a, **kw: {"oidc": {"enabled": True}})
    # The installed middleware is constructed at startup. Replace its options for this test.
    middleware = next(m for m in main.app.user_middleware if m.cls is SessionMiddleware)
    monkeypatch.setitem(middleware.kwargs, "path", settings.cookie_path)
    monkeypatch.setattr(main.app, "middleware_stack", None)
    class Provider:
        info = None
        async def authorize_redirect(self, request, callback):
            assert callback == "https://example.test" + base + "/api/auth/sso/callback"
            request.session["state"] = "nonce-and-pkce-fixture"
            from fastapi.responses import RedirectResponse
            return RedirectResponse("https://identity.test/authorize")
        async def authorize_access_token(self, request):
            if self.info is None:
                raise ValueError("invalid state")
            return {"userinfo": self.info}
    provider = Provider()
    monkeypatch.setattr(main, "oidc_client", lambda cfg: provider)
    response = client.get("/api/auth/sso/login", follow_redirects=False)
    assert response.headers["location"] == "https://identity.test/authorize"
    assert "path=" + base + "/" in response.headers["set-cookie"].lower()
    response = client.get("/api/auth/sso/callback", follow_redirects=False)
    assert response.headers["location"] == base + "/login/?error=sso"
    provider.info = {"iss": "https://identity.test", "sub": "subject", "email": "admin@atlas.test"}
    response = client.get("/api/auth/sso/callback", follow_redirects=False)
    assert response.headers["location"] == base + "/login/?error=provisioning"
    from app.db import DB, User, Identity
    from sqlalchemy import select
    with DB() as db:
        user = db.scalar(select(User).where(User.email == "admin@atlas.test"))
        user_id = user.id
        db.add(Identity(issuer="https://identity.test", subject="subject", user_id=user.id))
        db.commit()
    response = client.get("/api/auth/sso/callback", follow_redirects=False)
    assert response.headers["location"] == base + "/"
    assert any("atlas_session=" in cookie and "Path=" + base + "/" in cookie
               for cookie in response.headers.get_list("set-cookie"))
    with DB() as db:
        db.get(User, user_id).active = False
        db.commit()
    response = client.get("/api/auth/sso/callback", follow_redirects=False)
    assert response.headers["location"] == base + "/login/?error=disabled"
    # Discard the test middleware stack with its temporary cookie settings.
    main.app.middleware_stack = None


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_stripped_proxy_static_redirect_and_stream(base, tmp_path):
    from app.public_path import PublicPathMiddleware
    from types import SimpleNamespace
    app = FastAPI()
    app.add_middleware(PublicPathMiddleware, configuration=SimpleNamespace(base_path=base, public_origin="https://example.test"))
    @app.post("/api/stream")
    async def stream():
        async def chunks():
            yield "event: token\ndata: {\"text\":\"hello\"}\n\n"
            yield "event: done\ndata: {}\n\n"
        return StreamingResponse(chunks(), media_type="text/event-stream")
    (tmp_path / "login").mkdir()
    (tmp_path / "login" / "index.html").write_text("login")
    (tmp_path / "asset.js").write_text("asset")
    app.mount("/", StaticFiles(directory=tmp_path, html=True))
    with TestClient(app, base_url="https://example.test") as proxy:
        assert proxy.get("/login/").text == "login"
        assert proxy.get("/asset.js").text == "asset"
        response = proxy.get("/login?return=1", headers={"Host": "evil.test", "X-Forwarded-Proto": "http"}, follow_redirects=False)
        assert response.headers["location"] == "https://example.test" + base + "/login/?return=1"
        response = proxy.post("/api/stream", headers={"X-Forwarded-Prefix": "/evil", "X-Forwarded-Host": "evil.test", "X-Forwarded-Proto": "http"})
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "hello" in response.text and "event: done" in response.text


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_password_change_and_secure_cookie(client, monkeypatch, base):
    monkeypatch.setattr(settings, "base_path", base)
    monkeypatch.setattr(settings, "secure_cookies", True)
    response = client.post("/api/auth/login", json={
        "email": "admin@atlas.test", "password": "An-integration-passphrase-2026"})
    cookie = response.headers["set-cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    client.headers["Cookie"] = "atlas_session=" + response.cookies.get("atlas_session")
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    response = client.post("/api/auth/password", json={
        "current": "An-integration-passphrase-2026", "password": "Changed-integration-password-2026"})
    assert response.status_code == 200
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_generated_resource_urls(monkeypatch, base):
    from types import SimpleNamespace
    from app.modules import figures
    monkeypatch.setattr(settings, "base_path", base)
    class BrandingDB:
        def get(self, *args):
            return SimpleNamespace(value={"logo": "digest"})
    assert main.branding(BrandingDB())["logo_url"] == base + "/api/public/logo?v=digest"
    monkeypatch.setattr(figures, "figure_file", lambda *a: ({}, None, SimpleNamespace(title="Figure", id="doc")))
    assert figures.figure_payload(None, None, {}, "figure-ref")["url"] == base + "/api/assets/figure-ref/image"


@pytest.mark.parametrize("base", ["", "/atlas", "/apps/knowledge"])
def test_browser_cookie_scope_through_stripping_proxy(client, monkeypatch, base):
    from fastapi.responses import JSONResponse
    monkeypatch.setattr(settings, "base_path", base)
    async def proxy(scope, receive, send):
        if scope["path"] == "/other-app/":
            request = dict(scope["headers"])
            response = JSONResponse({"cookie": request.get(b"cookie", b"").decode()})
            return await response(scope, receive, send)
        scope = dict(scope)
        scope["path"] = scope["path"][len(base):] if base else scope["path"]
        scope["raw_path"] = scope["path"].encode()
        await main.app(scope, receive, send)
    # Underlying app lifespan/database are supplied by the client fixture.
    browser = TestClient(proxy, base_url="http://testserver")
    response = browser.post(base + "/api/auth/login", json={
        "email": "admin@atlas.test", "password": "An-integration-passphrase-2026"})
    assert response.status_code == 200
    assert browser.get(base + "/api/auth/me").status_code == 200
    cookie = browser.get("/other-app/").json()["cookie"]
    assert ("atlas_session=" in cookie) is (not bool(base))
    response = browser.post(base + "/api/auth/logout", headers={"X-CSRF-Token": response.json()["csrf"]})
    assert response.status_code == 200
    assert browser.get(base + "/api/auth/me").status_code == 401
    browser.close()


def test_invalid_settings_do_not_print_secrets():
    with pytest.raises(ValueError) as error:
        Settings(_env_file=None, public_url="https://example.test/app", base_path="/other",
                 secret_key="PRIVATE-TEST-SECRET")
    assert "PRIVATE-TEST-SECRET" not in str(error.value)
