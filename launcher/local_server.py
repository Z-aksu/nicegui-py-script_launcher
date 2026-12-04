"""为桌面窗口提供仅限本次启动会话访问的本地 NiceGUI 服务。"""

import asyncio
import secrets
import socket
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from threading import Event, Thread

import uvicorn
from fastapi import FastAPI
from nicegui import app as nicegui_app
from nicegui import ui
from starlette.requests import HTTPConnection
from starlette.responses import PlainTextResponse, RedirectResponse

from . import TITLE
from .system import ICON

SESSION_COOKIE = "script_launcher_session"


class LocalSessionMiddleware:
    """同时保护页面请求与 Socket.IO 的 HTTP、WebSocket 连接。"""

    def __init__(self, app, *, address: str, token: str):
        self.app = app
        self.address = address
        self.origin = f"http://{address}"
        self.token = token.encode("ascii")
        self.cookie_name = f"{SESSION_COOKIE}_{address.rpartition(':')[2]}"

    async def __call__(self, scope, receive, send):
        protocol = scope["type"]
        if protocol not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        request = HTTPConnection(scope)
        origin = request.headers.get("origin", self.origin)
        if request.headers.get("host") == self.address and origin == self.origin:
            if protocol == "http" and scope["method"] == "GET" and scope["path"].startswith("/_open/"):
                key = scope["path"].removeprefix("/_open/").encode("utf-8")
                if secrets.compare_digest(key, self.token):
                    response = RedirectResponse(
                        "/", 303, {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
                    )
                    response.set_cookie(
                        self.cookie_name, self.token.decode("ascii"), httponly=True, samesite="strict"
                    )
                    await response(scope, receive, send)
                    return
            cookie = request.cookies.get(self.cookie_name, "").encode("utf-8")
            if secrets.compare_digest(cookie, self.token):
                await self.app(scope, receive, send)
                return

        if protocol == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)


class LocalServer(AbstractContextManager):
    def __init__(self, shutdown: Callable[[], Awaitable[None]]):
        self._ready = Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._failure: BaseException | None = None
        self._socket = socket.socket()
        try:
            self._socket.bind(("127.0.0.1", 0))
            self.port = self._socket.getsockname()[1]
            address = f"127.0.0.1:{self.port}"
            token = secrets.token_urlsafe(32)
            self.entry_url = f"http://{address}/_open/{token}"

            web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
            web.add_middleware(LocalSessionMiddleware, address=address, token=token)
            nicegui_app.on_shutdown(shutdown)
            ui.run_with(
                web,
                title=TITLE,
                favicon=ICON,
                language="zh-CN",
                tailwind=False,
                binding_refresh_interval=None,
                show_welcome_message=False,
            )
            config = uvicorn.Config(web, log_config=None, access_log=False, timeout_graceful_shutdown=3)
            self._server = uvicorn.Server(config)
            self._thread = Thread(target=self._serve, name="NiceGUI")
        except BaseException:
            self._socket.close()
            raise

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        serve = asyncio.create_task(self._server.serve(sockets=[self._socket]))
        while not self._server.started and not serve.done():
            await asyncio.sleep(0.01)
        self._ready.set()
        await serve

    def _serve(self) -> None:
        try:
            asyncio.run(self._run())
        except BaseException as exc:
            self._failure = exc
        finally:
            self._ready.set()

    def __enter__(self):
        self._thread.start()
        if not self._ready.wait(10) or not self._server.started:
            self.__exit__(None, None, None)
            raise RuntimeError("本地界面服务启动失败。") from self._failure
        return self

    def submit(self, action: Callable[[], Awaitable[None]]) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: asyncio.create_task(action()))

    def wait(self) -> None:
        while self._thread.is_alive():
            self._thread.join(0.25)

    def __exit__(self, *_):
        self._server.should_exit = True
        self.wait()
        self._socket.close()
