"""系统托盘、原生选择器和桌面窗口的生命周期。"""

import asyncio
import logging
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING

import webview

from . import TITLE
from .system import ICON, MACOS, WINDOWS, message_box

if TYPE_CHECKING:
    import pystray
    from .local_server import LocalServer
    from .service import LauncherService

log = logging.getLogger(__name__)


class DesktopWindow:
    def __init__(self, service: "LauncherService"):
        self.service = service
        self._server: LocalServer | None = None
        self._window: webview.Window | None = None
        self._tray: "pystray.Icon | None" = None
        self._tray_ready = Event()
        self._allow_close = Event()
        self._visible = Event()
        self._minimized = Event()
        self._hint_shown = False
        self._renderer = None
        self._exit_requested = False
        self._window_actions = asyncio.Lock()
        self._file_dialog = asyncio.Lock()

    @property
    def visible(self) -> bool:
        return self._visible.is_set() and not self._minimized.is_set()

    async def choose_path(
        self, initial: str, *, folder: bool = False, file_types: tuple[str, ...] = ()
    ) -> str | None:
        if self._window is None:
            return None
        async with self._file_dialog:
            path = Path(initial) if initial else Path.home()
            directory = await asyncio.to_thread(lambda: path if path.is_dir() else path.parent)
            result = await asyncio.to_thread(
                self._choose_on_window_thread,
                webview.FileDialog.FOLDER if folder else webview.FileDialog.OPEN,
                str(directory),
                file_types,
            )
        return str(result[0]) if result else None

    def _choose_on_window_thread(self, kind, directory: str, file_types: tuple[str, ...]):
        if not WINDOWS:
            return self._window.create_file_dialog(kind, directory=directory, file_types=file_types)
        # WinForms 文件选择器使用 COM，需要在原生窗口的 STA 线程打开。
        from System import Action  # Loaded by pywebview after initializing WinForms.

        result = None

        def show_dialog():
            nonlocal result
            result = self._window.create_file_dialog(kind, directory=directory, file_types=file_types)

        self._window.native.Invoke(Action(show_dialog))
        return result

    def _check_renderer(self, renderer: str) -> bool:
        self._renderer = renderer
        return renderer == "edgechromium"

    def open(self, server: "LocalServer") -> None:
        self._server = server
        self._window = webview.create_window(
            TITLE,
            server.entry_url,
            width=1120,
            height=720,
            min_size=(800, 500),
            text_select=True,
        )
        if WINDOWS:
            self._window.events.initialized += self._check_renderer
        self._window.events.closing += self._on_close
        self._window.events.minimized += self._minimized.set
        self._window.events.restored += self._minimized.clear
        self._window.events.maximized += self._minimized.clear
        self._visible.set()

        if not WINDOWS:
            webview.start(gui="cocoa" if MACOS else None)
            return

        self._open_windows()

    def _open_windows(self) -> None:
        import pystray
        from PIL import Image

        with Image.open(ICON) as image:
            tray_icon = image.convert("RGBA")
        self._tray = pystray.Icon(
            "NiceGuiScriptLauncher",
            tray_icon,
            TITLE,
            pystray.Menu(
                pystray.MenuItem(f"打开{TITLE}", self._on_restore, default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(f"退出{TITLE}", self._on_exit),
            ),
        )
        tray_thread = Thread(target=self._run_tray, name="系统托盘", daemon=True)
        try:
            webview.start(tray_thread.start, gui="edgechromium", icon=str(ICON))
            if self._renderer != "edgechromium":
                raise RuntimeError(f"请安装 Microsoft Edge WebView2 Runtime 后重新打开{TITLE}。")
        finally:
            if tray_thread.is_alive():
                self._tray.stop()
                tray_thread.join(timeout=3)

    def _run_tray(self) -> None:
        def show_icon(icon):
            try:
                icon.visible = True
                self._tray_ready.set()
            except Exception:
                log.exception("无法显示托盘图标")

        try:
            self._tray.run(setup=show_icon)
        except Exception:
            log.exception("无法创建托盘")
        finally:
            self._tray_ready.clear()

    def _on_close(self) -> bool:
        if self._allow_close.is_set():
            return True
        # closing 必须立即返回是否允许关闭，隐藏与确认在服务器线程协调。
        self._server.submit(self._hide if self._tray_ready.is_set() else self._exit)
        return False

    def _on_restore(self, *_):
        self._server.submit(self._restore)

    def _on_exit(self, *_):
        self._server.submit(self._exit)

    async def _hide(self) -> None:
        async with self._window_actions:
            if self._exit_requested:
                return
            await asyncio.to_thread(self._window.hide)
            self._visible.clear()
            if not self._hint_shown:
                self._hint_shown = True
                try:
                    await asyncio.to_thread(self._tray.notify, "窗口已收起，正在运行的脚本会继续运行。")
                except Exception:
                    log.debug("托盘提示不可用", exc_info=True)

    async def _restore(self) -> None:
        async with self._window_actions:
            if self._exit_requested:
                return
            await asyncio.to_thread(self._window.show)
            if self._minimized.is_set():
                await asyncio.to_thread(self._window.restore)
            self._visible.set()

    def _close_window(self) -> None:
        if not WINDOWS:
            self._window.destroy()
            return
        from System import Action
        from System.Windows.Forms import Application

        form = self._window.native

        def close() -> None:
            # WinForms Run() 没有绑定主窗体，关闭窗口后显式结束它的线程循环。
            try:
                form.Close()
            finally:
                Application.ExitThread()

        form.BeginInvoke(Action(close))

    async def _exit(self) -> None:
        if self._exit_requested:
            return
        self._exit_requested = True
        try:
            if self.service.has_active_runs():
                confirmed = await asyncio.to_thread(
                    self._window.create_confirmation_dialog,
                    f"退出{TITLE}",
                    "还有任务在运行。停止所有任务并退出？",
                )
                if not confirmed:
                    return
            await self.service.shutdown()
            self._allow_close.set()
            await asyncio.to_thread(self._close_window)
        except Exception as exc:
            log.exception("退出%s失败", TITLE)
            await asyncio.to_thread(message_box, f"退出{TITLE}失败。\n\n{exc}", error=True)
        finally:
            self._exit_requested = False
