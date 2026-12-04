"""启动 POSIX 子进程，用独立进程组管理同一次运行。"""

import os
import selectors
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

from .config import Script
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

    def _terminate(self):
        if self._process is not None:
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _read_output(self, process: subprocess.Popen):
        with selectors.DefaultSelector() as pipes:
            pipes.register(process.stdout, selectors.EVENT_READ, "stdout")
            pipes.register(process.stderr, selectors.EVENT_READ, "stderr")
            while pipes.get_map():
                for key, _ in pipes.select(timeout=0.2):
                    if chunk := os.read(key.fd, 8192):
                        self._append(chunk, key.data)
                    else:
                        pipes.unregister(key.fileobj)
                        self._append(b"", key.data)
                with self._lock:
                    if self._stop_requested and process.poll() is not None:
                        break
            for key in pipes.get_map().values():
                self._append(b"", key.data)

    def _run(self):
        process = None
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
            self._append("\n")

            # 在独立会话中启动。停止与启动并发时，仍会清理这组进程。
            with self._lock:
                if self._stop_requested:
                    return
                process = subprocess.Popen(
                    command, cwd=cwd, env=env, start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                self._process = process
                self._status = "运行中"
            self._read_output(process)
            # 读取完成后，仍保留进程组，供停止操作结束关闭了日志的子进程。
            exit_code = process.wait()
            status = "已完成 · 退出码 0" if exit_code == 0 else f"运行失败 · 退出码 {exit_code}"
        except (OSError, LookupError, ValueError, RuntimeError) as exc:
            status = "运行失败" if process is not None else "启动失败"
            self._append(f"\n{status}：{exc}\n")
        finally:
            if process is not None:
                with self._lock:
                    self._terminate()
                    self._process = None
                process.wait()
                process.stdout.close()
                process.stderr.close()
            with self._lock:
                self._status = "已停止" if self._stop_requested else status
                self._running = False
