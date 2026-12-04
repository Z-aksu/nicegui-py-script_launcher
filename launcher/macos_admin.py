"""macOS sudo 启动协议。状态和停止信号独立于脚本日志。"""

import errno
import os
import re
import signal
import socket
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

SUDO = "/usr/bin/sudo"
WAITING = "等待管理员授权"
VERIFYING = "正在验证管理员权限"
CANCELLED = "授权已取消"
DENIED = "授权失败"
SUDO_PREFIX = re.compile(r"^\s*(?:/usr/bin/)?sudo(?=\s|$)")
PLAIN_COMMAND = re.compile(r"[\w./][\w./-]*(?:[ \t]+[\w./=-]+)*")


def legacy_sudo_command(target: str) -> str | None:
    """只为无选项和 Shell 运算符的旧命令提供显式转换。"""
    prefix = SUDO_PREFIX.match(target)
    if prefix:
        command = target[prefix.end():].strip()
        if PLAIN_COMMAND.fullmatch(command):
            return command
    return None


def validate_admin_command(target: str) -> None:
    if SUDO_PREFIX.match(target):
        raise ValueError("已启用管理员权限，请移除命令开头的 sudo。")


def helper_directory() -> Path:
    if bundle := getattr(sys, "_MEIPASS", None):
        return Path(bundle) / "launcher" / "macos_helpers"
    return Path(__file__).resolve().parent.parent / "build" / "macos-helpers"


def _helpers() -> tuple[Path, Path]:
    directory = helper_directory()
    askpass = directory / "workbench-askpass"
    runner = directory / "workbench-admin-run"
    if not all(path.is_file() and os.access(path, os.X_OK) for path in (askpass, runner)):
        raise FileNotFoundError(
            "找不到 macOS 授权组件。请使用包含授权组件的打包版，"
            "或在 macOS 项目目录运行 python3 -m launcher.build_macos_helpers。"
        )
    return askpass, runner


def sudo_spawn_options() -> dict:
    # Finder 没有控制终端。同一应用进程及会话便于 sudo 复用自己的时间戳。
    try:
        terminal = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
    except OSError as exc:
        if sys.version_info >= (3, 11) and exc.errno in (errno.ENXIO, errno.ENODEV, errno.ENOENT):
            return {"process_group": 0}
    else:
        os.close(terminal)
    # 终端启动时隔离控制终端，避免 sudo 通过 PTY 改写停止通道。
    return {"start_new_session": True}


class AdminRun:
    def __init__(self, receiver: socket.socket, address: str, askpass: Path, runner: Path):
        self.receiver = receiver
        self.address = address
        self.askpass = askpass
        self.runner = runner
        self.ready = False
        self.cancelled = False

    @classmethod
    @contextmanager
    def open(cls):
        askpass, runner = _helpers()
        # Darwin 的 Unix 套接字地址有长度限制，用短且仅当前用户可访问的目录。
        with TemporaryDirectory(prefix="script-workbench-", dir="/tmp") as directory:
            address = f"{directory}/status"
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
                receiver.bind(address)
                receiver.setblocking(False)
                yield cls(receiver, address, askpass, runner)

    def launch_args(self, script, command, cwd, env):
        return [SUDO, "-A", "-u", "root", "--", str(self.runner), self.address, *command], dict(
            env,
            SUDO_ASKPASS=str(self.askpass),
            WORKBENCH_AUTH_STATUS=self.address,
            WORKBENCH_AUTH_NAME=script.name,
            WORKBENCH_AUTH_COMMAND=script.target,
            WORKBENCH_AUTH_DIRECTORY=str(cwd),
        )

    def read_status(self) -> str | None:
        status = None
        while True:
            try:
                event = self.receiver.recv(8)
            except BlockingIOError:
                return status
            if self.cancelled or self.ready:
                continue
            if event == b"W":
                status = WAITING
            elif event == b"V":
                status = VERIFYING
            elif event == b"C":
                self.cancelled = True
                status = CANCELLED
            elif event == b"R":
                self.ready = True
                status = "运行中"

    def stop(self, process) -> None:
        # 提权后的运行组件收到 EOF 后，负责收掉管理员进程和它的进程组。
        process.stdin.close()
        if self.ready:
            return
        # 撤掉状态地址，让已打开或刚启动的密码窗口都能取消。
        Path(self.address).unlink(missing_ok=True)
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
