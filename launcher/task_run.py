"""各平台共用的运行状态和日志缓冲。"""

import threading
from dataclasses import dataclass

from .logs import LogBuffer


@dataclass(frozen=True)
class RunView:
    status: str
    running: bool
    has_output: bool
    log_revision: int


class BaseTaskRun:
    def __init__(self, script):
        self.script = script
        self._lock = threading.Lock()
        self._stop_requested = False
        self._status = "启动中"
        self._running = True
        self._log_revision = 0
        self._log = LogBuffer()
        self._encodings = (script.encoding, script.stderr_encoding)
        # 窗口提前关闭时，也让挂起的子进程完成取消和句柄清理。
        self._thread = threading.Thread(target=self._run, daemon=False)

    def start(self):
        self._thread.start()

    def view(self) -> RunView:
        with self._lock:
            return RunView(self._status, self._running, self._log.has_process_output, self._log_revision)

    def output(self, encodings=None):
        with self._lock:
            snapshot = self._log.snapshot()
            choices = self._encodings if encodings is None else encodings
        return snapshot.render(*choices)

    def log_encodings(self):
        with self._lock:
            return self._encodings

    def set_log_encodings(self, encodings):
        with self._lock:
            self._encodings = encodings
            self._log_revision += 1

    def is_running(self):
        with self._lock:
            return self._running

    def stop(self):
        with self._lock:
            if not self._running or self._stop_requested:
                return
            self._stop_requested = True
            self._status = "停止中"
            self._terminate()

    def _terminate(self):
        raise NotImplementedError

    def _run(self):
        raise NotImplementedError

    def _append(self, data, stream=None):
        with self._lock:
            self._log.append(data, stream)
            self._log_revision += 1
