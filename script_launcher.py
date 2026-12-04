"""桌面启动入口。用 --browser 可以在浏览器内调试页面。"""

import argparse
import sys
from pathlib import Path

from launcher import TITLE
from launcher.config import ScriptStore, config_path
from launcher.desktop import DesktopWindow
from launcher.local_server import LocalServer
from launcher.process import prepare_external_programs
from launcher.service import LauncherService
from launcher.ui.page import register_page
from launcher.system import WINDOWS, message_box, single_instance


def main() -> None:
    parser = argparse.ArgumentParser(description=TITLE)
    parser.add_argument("--browser", action="store_true", help="在本机浏览器中调试")
    parser.add_argument("--config", type=Path, help="使用指定配置文件")
    args = parser.parse_args()

    path = args.config.resolve() if args.config else config_path()
    legacy_path = config_path(app_name="WxScriptLauncher") if WINDOWS and not args.config else None
    try:
        with single_instance(path) as acquired:
            if not acquired:
                hint = "可通过系统托盘恢复窗口。" if WINDOWS else "请切换到已打开的窗口。"
                message_box(f"{TITLE}已经打开。{hint}")
                return

            prepare_external_programs()
            service = LauncherService(ScriptStore(path), legacy_path)
            desktop = None if args.browser else DesktopWindow(service)
            register_page(service, desktop)
            with LocalServer(service.shutdown) as server:
                if desktop is None:
                    print(server.entry_url, flush=True)
                    server.wait()
                else:
                    desktop.open(server)
    except KeyboardInterrupt:
        return
    except Exception as exc:
        if args.browser:
            raise
        message_box(f"无法打开{TITLE}。\n\n{exc}", error=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
