from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import Settings, get_settings
from .services import Services

WEB = Path(__file__).parent / "web"
LOOPBACK = {"127.0.0.1", "localhost", "::1", "testserver"}


def _hostname(h: str) -> str:
    h = h.strip()
    return h[1:].split("]")[0] if h.startswith("[") else h.split(":")[0]


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Nexus", docs_url="/docs", version="0.1.0")
    app.state.services = services or Services(settings)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Loopback only, and no cross-origin state-changing requests (DNS-rebinding / CSRF defence).
        if _hostname(request.headers.get("host") or "") not in LOOPBACK:
            return JSONResponse({"detail": "loopback only"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).hostname not in LOOPBACK:
                return JSONResponse({"detail": "cross-origin request blocked"}, status_code=403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if not request.url.path.startswith("/api"):
            resp.headers.setdefault("Content-Security-Policy",
                                    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return resp

    app.include_router(router)

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def _port_free(host: str, port: int) -> bool:
    import socket

    with socket.socket() as sk:
        return sk.connect_ex((host, port)) != 0


def _open_browser_when_ready(url: str, host: str, port: int) -> None:
    import threading
    import time
    import webbrowser

    def wait_and_open() -> None:
        for _ in range(100):
            if not _port_free(host, port):
                webbrowser.open(url)
                return
            time.sleep(0.1)

    threading.Thread(target=wait_and_open, daemon=True).start()


def run() -> None:
    import os
    import sys

    import uvicorn

    s = get_settings()
    logging.basicConfig(level=s.log_level, format='{"t":"%(asctime)s","lvl":"%(levelname)s","msg":"%(message)s"}')
    url = f"http://{s.host}:{s.port}"
    if not _port_free(s.host, s.port):
        print(f"Port {s.port} is already in use (is Nexus already running?). Open {url}, "
              f"or start on another port: NEXUS_PORT=8766 ./run.sh")
        sys.exit(1)
    print(f"\n  Nexus is running at {url}\n  Data folder: {s.data_dir}\n  Press Ctrl+C to stop.\n")
    if os.environ.get("NEXUS_OPEN_BROWSER", "1") != "0":
        _open_browser_when_ready(url, s.host, s.port)
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level=s.log_level.lower())


if __name__ == "__main__":
    run()
