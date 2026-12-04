"""启动器使用的少量平台差异。"""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
PLATFORM = "windows" if WINDOWS else "macos" if MACOS else sys.platform
ICON = Path(__file__).with_name("assets") / "launcher.ico"


def executable_path() -> str:
    path = os.environ.get("PATH", os.defpath)
    if MACOS:
        # 从 Finder 启动时，环境通常不包含 Homebrew 安装目录。
        return os.pathsep.join(dict.fromkeys([*path.split(os.pathsep), "/opt/homebrew/bin", "/usr/local/bin"]))
    return path


if WINDOWS:
    from .windows import message_box, single_instance
else:
    import fcntl

    @contextmanager
    def single_instance(config: Path):
        config = config.resolve()
        lock = config.with_name(f"{config.name}.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True

    def message_box(text: str, *, error: bool = False) -> None:
        if sys.stderr is not None:
            print(text, file=sys.stderr)
