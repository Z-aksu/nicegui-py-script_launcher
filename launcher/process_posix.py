"""启动 POSIX 子进程，用独立进程组管理同一次运行。"""

import os
import selectors
import shlex
import shutil
import signal
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

from .config import Script
from .macos_admin import CANCELLED, DENIED, VERIFYING, AdminRun, sudo_spawn_options, validate_admin_command
from .system import MACOS, executable_path
from .task_run import BaseTaskRun


def _python(script: Script, cwd: Path) -> str:
    if executable := script.configured_python():
        return str(executable)
    directory = Path(script.target).parent
    for root in dict.fromkeys((cwd, directory, *directory.parents)):
        for environment in (".venv", "venv"):
            if executable := shutil.which(str(root / environment / "bin" / "python")):
                return executable
    if executable := shutil.which("python3", path=executable_path()):
        return executable
    raise FileNotFoundError("找不到 Python 3。请安装 Python，或在编辑脚本时指定解释器。")


def command_line(script: Script) -> tuple[list[str], Path]:
    if script.mode == "cmd":
        raise ValueError("CMD 命令需要在 Windows 运行。请在编辑脚本时改成 Shell 命令。")
    cwd = script.validate_directory()
    script.validate_script_file()
    if script.mode == "shell":
        if script.macos_admin:
            if not MACOS:
                raise ValueError("管理员权限运行需要 macOS。")
            validate_admin_command(script.target)
            return ["/bin/zsh", "-f", "-c", script.target], cwd
        return ["/bin/zsh" if MACOS else "/bin/sh", "-c", script.target], cwd
    if script.mode == "python":
        prefix = [_python(script, cwd), "-u"]
    else:
        node = shutil.which("node", path=executable_path())
        if not node:
            raise FileNotFoundError("找不到 Node.js。请确认 node 位于 PATH 中。")
        prefix = [node]
    return [*prefix, script.target, *shlex.split(script.arguments)], cwd


class TaskRun(BaseTaskRun):
    def __init__(self, script: Script):
        super().__init__(script)
        self._process: subprocess.Popen | None = None
        self._admin: AdminRun | None = None

    def _terminate(self):
        if self._admin is not None and self._process is not None:
            self._admin.stop(self._process)
        elif self._process is not None:
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _read_admin_status(self, process: subprocess.Popen, admin: AdminRun):
        status = admin.read_status()
        if status is not None:
            with self._lock:
                if not self._stop_requested:
                    self._status = status if status != CANCELLED else "正在取消授权"
                    if admin.cancelled:
                        admin.stop(process)

    def _read_output(self, process: subprocess.Popen, admin: AdminRun | None):
        with selectors.DefaultSelector() as pipes:
            drain_deadline = None
            pipes.register(process.stdout, selectors.EVENT_READ, "stdout")
            pipes.register(process.stderr, selectors.EVENT_READ, "stderr")
            if admin is not None:
                pipes.register(admin.receiver, selectors.EVENT_READ, "admin")
            while pipes.get_map():
                events = pipes.select(timeout=0.2)
                for key, _ in events:
                    if key.data == "admin":
                        self._read_admin_status(process, admin)
                        continue
                    if chunk := os.read(key.fd, 8192):
                        self._append(chunk, key.data)
                    else:
                        pipes.unregister(key.fileobj)
                        self._append(b"", key.data)
                with self._lock:
                    if self._stop_requested and process.poll() is not None:
                        break
                # 脱离进程组的进程可能继续写日志。给本次命令留下的输出有限的排空时间。
                if admin is not None and process.poll() is not None:
                    if not events or len(pipes.get_map()) == 1:
                        break
                    if drain_deadline is None:
                        drain_deadline = time.monotonic() + 1
                    elif time.monotonic() >= drain_deadline:
                        break
            for key in pipes.get_map().values():
                if key.data != "admin":
                    self._append(b"", key.data)
            if admin is not None:
                self._read_admin_status(process, admin)

    def _run(self):
        process = None
        admin = None
        resources = ExitStack()
        status = "已停止"
        try:
            with self._lock:
                if self._stop_requested:
                    return
            self._append(f"> {self.script.command_preview()}\n工作目录：{self.script.directory()}\n")
            command, cwd = command_line(self.script)
            env = dict(os.environ, PATH=executable_path())
            env.setdefault("NO_COLOR", "1")
            if self.script.mode == "python":
                env["PYTHONIOENCODING"] = "utf-8"
                self._append(f"Python 启动命令：{shlex.join(command)}\n")
            stdin = subprocess.DEVNULL
            spawn_options = {"start_new_session": True}
            if self.script.macos_admin:
                self._append("运行方式：macOS 管理员权限\n")
                admin = resources.enter_context(AdminRun.open())
                command, env = admin.launch_args(self.script, command, cwd, env)
                stdin = subprocess.PIPE
                spawn_options = sudo_spawn_options()
            self._append("\n")

            with self._lock:
                if self._stop_requested:
                    return
                process = subprocess.Popen(
                    command, cwd=cwd, env=env, stdin=stdin,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, **spawn_options,
                )
                self._admin = admin
                self._process = process
                self._status = VERIFYING if admin is not None else "运行中"
            self._read_output(process, admin)
            # 读取完成后，仍保留进程组，供停止操作结束关闭了日志的子进程。
            exit_code = process.wait()
            if admin is not None and admin.cancelled:
                status = CANCELLED
                self._append("\n已取消管理员授权。\n")
            elif admin is not None and not admin.ready:
                status = f"{DENIED} · 退出码 {exit_code}"
            else:
                status = "已完成 · 退出码 0" if exit_code == 0 else f"运行失败 · 退出码 {exit_code}"
        except (OSError, LookupError, ValueError, RuntimeError) as exc:
            status = "运行失败" if process is not None else "启动失败"
            self._append(f"\n{status}：{exc}\n")
        finally:
            if process is not None:
                with self._lock:
                    if admin is None or process.poll() is None:
                        self._terminate()
                    if admin is not None:
                        process.stdin.close()
                    self._admin = None
                    self._process = None
                process.wait()
                process.stdout.close()
                process.stderr.close()
            resources.close()
            with self._lock:
                self._status = "已停止" if self._stop_requested else status
                self._running = False
