"""在 Windows Job 中启动和停止子进程。"""

import _winapi
import ctypes
import msvcrt
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path
from time import sleep

from . import TITLE
from .config import Script
from .directories import find_executable, path_directories
from .task_run import BaseTaskRun

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


class BasicJobLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JobIOCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class JobLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", BasicJobLimits),
        ("IoInfo", JobIOCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JobAccounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_longlong),
        ("TotalKernelTime", ctypes.c_longlong),
        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.SetInformationJobObject.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
)
kernel32.SetInformationJobObject.restype = wintypes.BOOL
kernel32.QueryInformationJobObject.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.QueryInformationJobObject.restype = wintypes.BOOL
kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
kernel32.ResumeThread.restype = wintypes.DWORD
kernel32.GetOEMCP.restype = wintypes.UINT
kernel32.GetSystemDirectoryW.argtypes = (wintypes.LPWSTR, wintypes.UINT)
kernel32.GetSystemDirectoryW.restype = wintypes.UINT
kernel32.SetDllDirectoryW.argtypes = (wintypes.LPCWSTR,)


def prepare_external_programs():
    # PyInstaller 会把解包目录加入 DLL 搜索路径。外部 Node 和 CMD 应使用系统默认顺序。
    if getattr(sys, "frozen", False) and not kernel32.SetDllDirectoryW(None):
        raise ctypes.WinError(ctypes.get_last_error())


def python_command(script, cwd):
    if executable := script.configured_python():
        return [str(executable)]

    script_directory = Path(script.target).parent
    roots = dict.fromkeys((cwd, script_directory, *script_directory.parents))
    executable = find_executable(
        root / environment / "Scripts" / "python.exe" for root in roots for environment in (".venv", "venv")
    )
    if executable:
        return [str(executable)]

    directories = tuple(path_directories())
    # WindowsApps 同时可能提供 Python 或商店占位入口，放在普通安装之后。
    regular = [directory for directory in directories if directory.name.casefold() != "windowsapps"]
    if executable := find_executable(directory / "python.exe" for directory in regular):
        return [str(executable)]
    if launcher := find_executable(directory / "py.exe" for directory in directories):
        return [str(launcher), "-3"]
    if executable := find_executable(directory / "python.exe" for directory in directories):
        return [str(executable)]
    raise FileNotFoundError("找不到 Python。请安装 Python，或在编辑脚本时指定 python.exe。")


def command_line(script: Script):
    if script.mode == "shell":
        raise ValueError("Shell 命令需要在 macOS 运行。请在编辑脚本时改成 CMD 命令。")
    cwd = script.validate_directory()
    script.validate_script_file()

    if script.mode == "python":
        parts = python_command(script, cwd)
        prefix = subprocess.list2cmdline([*parts, "-u", script.target])
        return parts[0], f"{prefix} {script.arguments}".rstrip(), cwd

    if script.mode == "node":
        executable = shutil.which("node.exe", path=os.environ.get("PATH", ""))
        if not executable:
            raise FileNotFoundError(f"找不到 node.exe。请检查 Node.js 是否已加入 PATH，再重新打开{TITLE}。")
        prefix = subprocess.list2cmdline([executable, script.target])
        return executable, f"{prefix} {script.arguments}".rstrip(), cwd

    directory = ctypes.create_unicode_buffer(32768)
    length = kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise ctypes.WinError(ctypes.get_last_error())
    executable = str(Path(directory.value) / "cmd.exe")
    # /s 去掉这对外层引号，让用户粘贴的引号和 CMD 运算符原样交给 CMD。
    command = f"chcp 65001 >nul & {script.target}" if script.cmd_utf8 else script.target
    return executable, f'"{executable}" /d /s /c "{command}"', cwd


def spawn_suspended(executable, command, cwd, python_encoding=None):
    environment = os.environ.copy()
    environment.setdefault("NO_COLOR", "1")
    if python_encoding:
        environment["PYTHONIOENCODING"] = python_encoding
        environment["PYTHON_MANAGER_AUTOMATIC_INSTALL"] = "false"
    with ExitStack() as read_ends, ExitStack() as write_ends, open(os.devnull, "rb") as no_input:
        read_stdout, write_stdout = os.pipe()
        read_ends.callback(os.close, read_stdout)
        write_ends.callback(os.close, write_stdout)
        read_stderr, write_stderr = os.pipe()
        read_ends.callback(os.close, read_stderr)
        write_ends.callback(os.close, write_stderr)
        handles = [msvcrt.get_osfhandle(fd) for fd in (no_input.fileno(), write_stdout, write_stderr)]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        startup = subprocess.STARTUPINFO(
            dwFlags=subprocess.STARTF_USESTDHANDLES,
            hStdInput=handles[0],
            hStdOutput=handles[1],
            hStdError=handles[2],
            lpAttributeList={"handle_list": handles},
        )
        # 先暂停进程，在它有机会生成子进程前加入 Windows Job。
        process, thread, _, _ = _winapi.CreateProcess(
            executable,
            command,
            None,
            None,
            True,
            subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED,
            environment,
            str(cwd),
            startup,
        )
        # 读取端交给 TaskRun。父进程及时关闭写入端，子进程退出后才会收到 EOF。
        read_ends.pop_all()
    return process, thread, read_stdout, read_stderr



class TaskRun(BaseTaskRun):
    def __init__(self, script):
        super().__init__(script)
        self._job = None

    def _terminate(self):
        # Job 句柄只在持有锁时关闭。关闭最后一个句柄会结束整组进程。
        if self._job is not None:
            _winapi.CloseHandle(self._job)
            self._job = None

    def _read_stream(self, fd, stream):
        try:
            with os.fdopen(fd, "rb", closefd=False) as output:
                while chunk := output.read1(8192):
                    self._append(chunk, stream)
        except OSError:
            # 关闭 Job，让另一条管道的读取也能结束。
            with self._lock:
                self._terminate()
            raise
        finally:
            self._append(b"", stream)

    def _wait_for_children(self):
        # 子进程即使没有继承日志管道，也仍属于这次运行。
        accounting = JobAccounting()
        while True:
            with self._lock:
                if self._job is None:
                    return
                if not kernel32.QueryInformationJobObject(
                    self._job,
                    JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                    ctypes.byref(accounting),
                    ctypes.sizeof(accounting),
                    None,
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not accounting.ActiveProcesses:
                    return
            sleep(0.1)

    def _resume_in_job(self, process, thread):
        self._job = kernel32.CreateJobObjectW(None, None)
        if not self._job:
            self._job = None
            raise ctypes.WinError(ctypes.get_last_error())
        limits = JobLimits()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            self._job,
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel32.AssignProcessToJobObject(self._job, process):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel32.ResumeThread(thread) == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())

    def _run(self):
        process = None
        read_stdout = read_stderr = None
        resumed = False
        status = "已停止"
        try:
            with self._lock:
                if self._stop_requested:
                    return

            is_python = self.script.mode == "python"
            self._append(f"> {self.script.command_preview()}\n工作目录：{self.script.directory()}\n")
            python_encoding = None
            if is_python:
                python_encoding = (
                    "utf-8" if self.script.python_io_encoding == "utf8" else f"cp{kernel32.GetOEMCP()}"
                )
            executable, command, cwd = command_line(self.script)
            if is_python:
                self._append(f"Python 启动命令：{command}\n")
            self._append("\n")
            with self._lock:
                if self._stop_requested:
                    return

            process, thread, read_stdout, read_stderr = spawn_suspended(
                executable, command, cwd, python_encoding
            )
            try:
                # 路径检查和创建进程可能耗时。只在加入 Job 并恢复执行时与停止操作互斥。
                with self._lock:
                    if self._stop_requested:
                        return
                    self._resume_in_job(process, thread)
                    resumed = True
                    self._status = "运行中"
            finally:
                try:
                    if not resumed:
                        _winapi.TerminateProcess(process, 1)
                finally:
                    _winapi.CloseHandle(thread)

            # 两路必须同时读取。任一路写满都会让子进程阻塞。
            with ThreadPoolExecutor(max_workers=1) as reader:
                errors = reader.submit(self._read_stream, read_stderr, "stderr")
                self._read_stream(read_stdout, "stdout")
                errors.result()
            _winapi.WaitForSingleObject(process, _winapi.INFINITE)
            exit_code = _winapi.GetExitCodeProcess(process)
            self._wait_for_children()
            status = "已完成 · 退出码 0" if exit_code == 0 else f"运行失败 · 退出码 {exit_code}"
        except (OSError, LookupError, ValueError, RuntimeError) as exc:
            status = "运行失败" if resumed else "启动失败"
            self._append(f"\n{status}：{exc}\n")
        finally:
            if read_stdout is not None:
                os.close(read_stdout)
                os.close(read_stderr)
            with self._lock:
                self._terminate()
                if process is not None:
                    _winapi.CloseHandle(process)
                self._status = "已停止" if self._stop_requested else status
                self._running = False
