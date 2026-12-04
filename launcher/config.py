"""脚本配置及其本地存储。界面成功写盘后再替换内存中的列表。"""

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import NamedTemporaryFile

from .directories import FILE_MANAGER, DirectoryTool, DirectoryTools
from .logs import normalize_encoding
from .system import MACOS, WINDOWS

SCRIPT_FILE_SUFFIXES = {"node": (".js", ".mjs", ".cjs"), "python": (".py", ".pyw")}
UNGROUPED_NAME = "未分组"
GROUP_NAME_LIMIT = 40


def absolute_saved_path(value: str) -> bool:
    return PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute()


@dataclass(frozen=True)
class ScriptGroup:
    id: str
    name: str

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("分组 ID 无效。")
        if not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= GROUP_NAME_LIMIT:
            raise ValueError(f"请输入 1 至 {GROUP_NAME_LIMIT} 个字符的分组名称。")
        if any(character in self.name for character in "\0\r\n\t"):
            raise ValueError("请输入单行分组名称。")
        if self.name.strip() == UNGROUPED_NAME:
            raise ValueError("「未分组」是系统分组，请使用其他名称。")


@dataclass(frozen=True)
class Script:
    id: str
    name: str
    mode: str
    target: str
    cwd: str = ""
    arguments: str = ""
    encoding: str = "auto"
    pinned: bool = False
    group_id: str | None = None
    python_executable: str = ""
    stderr_encoding: str = ""
    cmd_utf8: bool = False
    python_io_encoding: str = "utf8"
    macos_admin: bool = False

    def __post_init__(self):
        fields = (
            self.id,
            self.name,
            self.mode,
            self.target,
            self.cwd,
            self.arguments,
            self.encoding,
            self.python_executable,
            self.stderr_encoding,
            self.python_io_encoding,
        )
        if (
            any(not isinstance(value, str) for value in fields)
            or type(self.pinned) is not bool
            or type(self.cmd_utf8) is not bool
            or type(self.macos_admin) is not bool
        ):
            raise ValueError("脚本字段的类型不正确。")
        if self.group_id is not None and (not isinstance(self.group_id, str) or not self.group_id.strip()):
            raise ValueError("脚本分组无效。")
        if not all(value.strip() for value in (self.id, self.name, self.target)):
            raise ValueError("名称和命令或文件路径不能为空。")
        if any(character in value for value in fields for character in "\0\r\n"):
            raise ValueError("请填写单行命令、路径和参数。")
        suffixes = SCRIPT_FILE_SUFFIXES.get(self.mode)
        if self.mode not in ("cmd", "shell") and suffixes is None:
            raise ValueError("脚本类型不受支持。")
        if self.macos_admin and self.mode != "shell":
            raise ValueError("macOS 管理员权限仅支持 Shell 命令。")
        if self.python_io_encoding not in ("utf8", "oem"):
            raise ValueError("Python 启动编码不受支持。")
        object.__setattr__(self, "encoding", normalize_encoding(self.encoding))
        if self.stderr_encoding:
            object.__setattr__(self, "stderr_encoding", normalize_encoding(self.stderr_encoding))
        if self.cwd and not absolute_saved_path(self.cwd):
            raise ValueError("请填写工作目录的完整路径，或留空。")
        if suffixes:
            script = Path(self.target)
            if not absolute_saved_path(self.target) or script.suffix.lower() not in suffixes:
                extensions = "、".join(suffixes)
                raise ValueError(f"请选择脚本文件的完整路径（{extensions}）。")
        if self.python_executable:
            windows_path = PureWindowsPath(self.python_executable)
            if (
                self.mode != "python" or not absolute_saved_path(self.python_executable)
                or (windows_path.is_absolute() and windows_path.suffix.lower() != ".exe")
            ):
                raise ValueError("请填写 Python 解释器的完整路径，或留空自动查找。")

    def directory(self):
        if self.cwd:
            return Path(self.cwd)
        if self.mode in SCRIPT_FILE_SUFFIXES:
            target = Path(self.target)
            if target.is_absolute():
                return target.parent
            foreign_path = PurePosixPath(self.target) if WINDOWS else PureWindowsPath(self.target)
            return Path(str(foreign_path.parent))
        return Path.home()

    def validate_directory(self):
        cwd = self.directory()
        if not cwd.is_absolute():
            raise ValueError("工作目录需要使用当前系统的完整路径。")
        if self.mode == "cmd" and cwd.drive.startswith("\\\\"):
            raise ValueError("CMD 工作目录需要使用盘符路径。网络共享请使用已映射的网络驱动器。")
        if not cwd.is_dir():
            raise FileNotFoundError(f"工作目录不存在：{cwd}")
        return cwd

    def validate_script_file(self):
        if self.mode in SCRIPT_FILE_SUFFIXES:
            script = Path(self.target)
            if not script.is_absolute() or not script.is_file():
                raise FileNotFoundError(f"找不到脚本文件：{self.target}")

    def configured_python(self):
        if self.python_executable:
            executable = Path(self.python_executable)
            if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
                raise FileNotFoundError(f"找不到 Python 解释器：{executable}")
            if WINDOWS and executable.suffix.lower() != ".exe":
                raise ValueError("请选择 Python 解释器的 .exe 文件。")
            return executable
        return None

    def command_preview(self):
        if self.mode in ("cmd", "shell"):
            return self.target
        executable = "node"
        if self.mode == "python":
            executable = f'"{self.python_executable}"' if self.python_executable else "python"
            executable += " -u"
        return f'{executable} "{self.target}" {self.arguments}'.rstrip()

    def saved_fields(self):
        fields = asdict(self)
        if not self.python_executable:
            del fields["python_executable"]
        if not self.stderr_encoding:
            del fields["stderr_encoding"]
        if not self.cmd_utf8:
            del fields["cmd_utf8"]
        if self.python_io_encoding == "utf8":
            del fields["python_io_encoding"]
        if not self.macos_admin:
            del fields["macos_admin"]
        return fields


def config_path(app_name: str = "NiceGuiScriptLauncher") -> Path:
    if MACOS:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / app_name / "scripts.json"


@dataclass
class LauncherConfig:
    scripts: list[Script]
    groups: list[ScriptGroup]
    appearance: dict | None = None
    directory_tools: dict[str, DirectoryTools] = field(default_factory=dict)

    def validate(self):
        if len({script.id for script in self.scripts}) != len(self.scripts):
            raise ValueError("脚本配置包含重复的 ID。")
        group_ids = {group.id for group in self.groups}
        if len(group_ids) != len(self.groups):
            raise ValueError("分组配置包含重复的 ID。")
        if len({group.name.strip().casefold() for group in self.groups}) != len(self.groups):
            raise ValueError("分组名称已存在。")
        if any(script.group_id is not None and script.group_id not in group_ids for script in self.scripts):
            raise ValueError("脚本配置引用了不存在的分组。")


class ScriptStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with self.path.open(encoding="utf-8-sig") as source:
                data = json.load(source)
        except FileNotFoundError:
            return LauncherConfig([], [])
        if (
            not isinstance(data, dict)
            or data.get("version") not in (1, 2, 3)
            or not isinstance(data.get("scripts"), list)
        ):
            raise ValueError("脚本配置格式不正确。")
        # 第一版脚本没有 group_id，读取时自动归入「未分组」。
        saved_groups = [] if data["version"] == 1 else data.get("groups")
        if not isinstance(saved_groups, list):
            raise ValueError("分组配置格式不正确。")
        if data["version"] < 3:
            scripts = [self._load_legacy_script(entry) for entry in data["scripts"]]
        else:
            scripts = [Script(**entry) for entry in data["scripts"]]
        config = LauncherConfig(
            scripts,
            [ScriptGroup(**entry) for entry in saved_groups],
            appearance=data.get("appearance"),
            directory_tools=self._load_directory_tools(data.get("directory_tools", {})),
        )
        config.validate()
        return config

    @staticmethod
    def _load_directory_tools(data) -> dict[str, DirectoryTools]:
        if not isinstance(data, dict):
            raise ValueError("打开工具配置格式不正确。")
        settings = {}
        for platform, entry in data.items():
            if not isinstance(entry, dict) or not isinstance(entry.get("tools"), list):
                raise ValueError("打开工具配置格式不正确。")
            settings[platform] = DirectoryTools(
                tuple(DirectoryTool(**tool) for tool in entry["tools"]), entry.get("default", FILE_MANAGER)
            )
        return settings

    @staticmethod
    def _load_legacy_script(entry):
        values = dict(entry)
        encoding = values.setdefault("encoding", "utf8")
        # 旧版用同一个选项控制解码和启动环境。迁移时保留两项设置。
        if values.get("mode") == "cmd":
            values["cmd_utf8"] = encoding == "utf8"
        elif values.get("mode") == "python":
            values["python_io_encoding"] = encoding
        return Script(**values)

    def save(self, scripts, groups=None, *, appearance=None, directory_tools=None):
        groups = [] if groups is None else groups
        LauncherConfig(scripts, groups).validate()
        data = {
            "version": 3,
            "scripts": [script.saved_fields() for script in scripts],
            "groups": [asdict(group) for group in groups],
        }
        if appearance is not None:
            data["appearance"] = appearance
        if directory_tools:
            data["directory_tools"] = {key: asdict(value) for key, value in directory_tools.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            # 在同一目录写好临时文件，再原子替换原文件。
            with NamedTemporaryFile(
                dir=self.path.parent,
                suffix=".tmp",
                mode="w",
                encoding="utf-8",
                delete=False,
            ) as output:
                temporary = Path(output.name)
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
