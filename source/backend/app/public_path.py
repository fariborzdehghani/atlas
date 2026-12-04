"""Restore ASGI public paths after a trusted proxy strips the application prefix."""
from urllib.parse import urlsplit


class PublicPathMiddleware:
    def __init__(self, app, configuration):
        self.app = app
        self.configuration = configuration

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            scope = dict(scope)
            base = self.configuration.base_path or ""
            # Like Uvicorn --root-path: ASGI path includes root_path. Do this once.
            # Forwarded-Prefix/Host/Proto are never used as application configuration.
            if base and scope.get("root_path") != base:
                scope["path"] = base + scope["path"]
                if "raw_path" in scope:
                    scope["raw_path"] = base.encode("ascii") + scope["raw_path"]
            scope["root_path"] = base
            public = urlsplit(self.configuration.public_origin)
            scope["scheme"] = public.scheme
            scope["server"] = (public.hostname, public.port or (443 if public.scheme == "https" else 80))
            scope["headers"] = [(key, value) for key, value in scope["headers"] if key != b"host"]
            scope["headers"].append((b"host", public.netloc.encode("ascii")))
        await self.app(scope, receive, send)
