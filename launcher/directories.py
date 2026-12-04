"""查找 Windows 工具并用它们打开脚本的工作目录。"""

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .system import MACOS, WINDOWS, executable_path

if WINDOWS:
    import winreg

APP_PATHS = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
REGISTRY_VIEWS = (
    (winreg.HKEY_CURRENT_USER, winreg.KEY_READ),
    (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_64KEY),
    (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_32KEY),
) if WINDOWS else ()
PROGRAM_FILES = ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
VSCODE_NAMES = {"microsoft visual studio code", "microsoft visual studio code (user)"}


def path_directories():
    for entry in executable_path().split(os.pathsep):
        path = Path(entry.strip('"'))
        if path.is_absolute():
            yield path


def install_directories(variable_names):
    for name in variable_names:
        if value := os.environ.get(name):
            yield Path(value)


def registered_vscode():
    # 安装程序会记录自定义安装位置，即使安装时没有勾选添加到 PATH。
    for root, access in REGISTRY_VIEWS:
        try:
            with winreg.OpenKey(root, UNINSTALL, access=access) as entries:
                for index in range(winreg.QueryInfoKey(entries)[0]):
                    try:
                        with winreg.OpenKey(entries, winreg.EnumKey(entries, index), access=access) as entry:
                            name, _ = winreg.QueryValueEx(entry, "DisplayName")
                            if isinstance(name, str) and name.casefold() in VSCODE_NAMES:
                                location, _ = winreg.QueryValueEx(entry, "InstallLocation")
                                if isinstance(location, str) and location:
                                    yield Path(os.path.expandvars(location.strip('"'))) / "Code.exe"
                    except OSError:
                        continue
        except OSError:
            continue


def vscode_candidates():
    for root, access in REGISTRY_VIEWS:
        try:
            with winreg.OpenKey(root, APP_PATHS + r"\Code.exe", access=access) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if isinstance(value, str):
                    yield Path(os.path.expandvars(value.strip('"')))
        except OSError:
            continue
    for directory in install_directories(("LOCALAPPDATA",)):
        yield directory / "Programs" / "Microsoft VS Code" / "Code.exe"
    for directory in install_directories(PROGRAM_FILES):
        yield directory / "Microsoft VS Code" / "Code.exe"
    for directory in path_directories():
        yield directory / "Code.exe"
        if directory.name.casefold() == "bin":
            # 官方安装程序加入 PATH 的是包含 code.cmd 的 bin 目录。
            yield directory.parent / "Code.exe"
    yield from registered_vscode()


def powershell_candidates():
    for directory in install_directories(PROGRAM_FILES):
        yield directory / "PowerShell" / "7" / "pwsh.exe"
    for directory in path_directories():
        yield directory / "pwsh.exe"
    for directory in install_directories(("SystemRoot",)):
        yield directory / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def find_executable(candidates):
    return next((path for path in candidates if path.is_absolute() and path.is_file()), None)


FILE_MANAGER = "file-manager"
FILE_MANAGER_NAME = "资源管理器" if WINDOWS else "访达" if MACOS else "文件管理器"


@dataclass(frozen=True)
class DirectoryTool:
    id: str
    name: str
    executable: str
    arguments: str = ""
    pass_directory: bool = True

    def __post_init__(self):
        fields = (self.id, self.name, self.executable, self.arguments)
        if any(not isinstance(value, str) or any(c in value for c in "\0\r\n") for value in fields):
            raise ValueError("请填写单行的名称、程序路径和参数。")
        if not self.id or self.id == FILE_MANAGER or not 1 <= len(self.name.strip()) <= 60:
            raise ValueError("打开工具需要一个 1 至 60 字符的名称。")
        if not self.executable.strip() or type(self.pass_directory) is not bool:
            raise ValueError("请填写启动程序的路径。")
        self.argument_list()

    def argument_list(self) -> list[str]:
        try:
            return shlex.split(self.arguments)
        except ValueError as exc:
            raise ValueError("参数引号未闭合。请用双引号包住带空格的参数。") from exc

    def program(self) -> Path:
        path = Path(self.executable).expanduser()
        is_bundle = MACOS and path.suffix.lower() == ".app"
        if is_bundle and path.is_absolute() and path.is_dir():
            return path
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise FileNotFoundError(f"找不到可启动的程序：{path}")
        if WINDOWS and path.suffix.lower() != ".exe":
            raise ValueError("请选择 Windows 的 .exe 启动文件。")
        return path


@dataclass(frozen=True)
class DirectoryTools:
    tools: tuple[DirectoryTool, ...] = ()
    default: str = FILE_MANAGER

    def __post_init__(self):
        ids = {tool.id for tool in self.tools}
        if len(ids) != len(self.tools) or self.default not in (ids | {FILE_MANAGER}):
            raise ValueError("打开工具配置有重复项，或默认项不存在。")

    def find(self, tool_id: str) -> DirectoryTool | None:
        return next((tool for tool in self.tools if tool.id == tool_id), None)

    def names(self) -> dict[str, str]:
        return {FILE_MANAGER: FILE_MANAGER_NAME, **{tool.id: tool.name for tool in self.tools}}


@cache
def detected_tools() -> DirectoryTools:
    tools = []
    if WINDOWS:
        if vscode := find_executable(vscode_candidates()):
            tools.append(DirectoryTool("vscode", "VS Code", str(vscode), "--new-window"))
        if powershell := find_executable(powershell_candidates()):
            tools.append(DirectoryTool("powershell", "PowerShell", str(powershell), "-NoLogo", False))
    elif MACOS:
        bundles = (Path("/Applications"), Path.home() / "Applications")
        vscode = next((root / "Visual Studio Code.app" for root in bundles
                       if (root / "Visual Studio Code.app").is_dir()), None)
        if vscode:
            tools.append(DirectoryTool("vscode", "VS Code", str(vscode)))
        elif code := shutil.which("code", path=executable_path()):
            tools.append(DirectoryTool("vscode", "VS Code", code, "--new-window"))
    return DirectoryTools(tuple(tools))


def open_working_directory(directory: Path, tool: DirectoryTool | None) -> None:
    if not directory.is_absolute() or not directory.is_dir():
        raise FileNotFoundError(f"工作目录不存在或无法访问：{directory}")
    if tool is None:
        if WINDOWS:
            os.startfile(directory)
        else:
            command = "/usr/bin/open" if MACOS else "xdg-open"
            subprocess.run([command, str(directory)], check=True, capture_output=True, text=True)
        return

    program = tool.program()
    arguments = tool.argument_list()
    if MACOS and program.suffix.lower() == ".app":
        command = ["/usr/bin/open", "-a", str(program)]
        if tool.pass_directory:
            command.append(str(directory))
        if arguments:
            command.extend(["--args", *arguments])
        subprocess.run(command, cwd=directory, check=True, capture_output=True, text=True)
        return

    flags = subprocess.CREATE_NEW_CONSOLE if WINDOWS and not tool.pass_directory else 0
    command = [str(program), *arguments]
    if tool.pass_directory:
        command.append(str(directory))
    subprocess.Popen(command, cwd=directory, creationflags=flags, env=dict(os.environ, PATH=executable_path()))
