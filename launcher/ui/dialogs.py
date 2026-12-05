"""创建和编辑脚本、分组及日志编码的弹窗。"""

import asyncio
from functools import partial
from uuid import uuid4

from nicegui import ui

from ..config import (
    GROUP_NAME_LIMIT,
    SCRIPT_FILE_SUFFIXES,
    UNGROUPED_NAME,
    Script,
    ScriptGroup,
)
from ..logs import ENCODING_LABELS, normalize_encoding
from ..macos_admin import legacy_sudo_command, validate_admin_command
from ..system import MACOS, WINDOWS
from .log_view import LogView

MODES = {"cmd": "CMD 命令", "shell": "Shell 命令", "node": "Node.js 文件", "python": "Python 文件"}
DEFAULT_MODE = "cmd" if WINDOWS else "shell"
INHERIT = "跟随正常输出"
SUBMIT_ON_ENTER = "(event) => { if (!event.isComposing && event.keyCode !== 229) emit(); }"
FILE_TYPES = {
    "node": ("Node 文件 (*.js;*.mjs;*.cjs)",),
    "python": ("Python 文件 (*.py;*.pyw)",),
}


async def confirm(title: str, question: str, action: str) -> bool:
    with ui.dialog() as dialog, ui.card().classes("dialog-card"):
        ui.label(title).classes("dialog-title")
        ui.label(question).classes("dialog-message")
        with ui.row().classes("dialog-actions"):
            ui.button("取消", on_click=dialog.close).props("flat no-caps")
            ui.button(action, on_click=partial(dialog.submit, True), color="negative").props(
                "unelevated no-caps"
            )
    try:
        return bool(await dialog)
    finally:
        dialog.delete()


class EncodingInput:
    def __init__(self, label: str, value: str, *, inherit: bool = False, on_change=None):
        shown = ENCODING_LABELS.get(value, value.upper()) if value else INHERIT
        with ui.row().classes("encoding-field"):
            self.input = ui.input(label, value=shown, on_change=on_change)
            self.input.props("outlined dense stack-label debounce=150").classes("field-grow")
            with ui.button(icon="expand_more").props(f'flat dense round aria-label="{label}选项"'):
                with ui.menu():
                    if inherit:
                        ui.menu_item(INHERIT, partial(self.input.set_value, INHERIT))
                    for choice in ENCODING_LABELS.values():
                        if WINDOWS or choice not in (ENCODING_LABELS["ansi"], ENCODING_LABELS["oem"]):
                            ui.menu_item(choice, partial(self.input.set_value, choice))
        self.inherit = inherit

    def value(self) -> str:
        value = self.input.value.strip()
        return "" if self.inherit and value in ("", INHERIT) else normalize_encoding(value)


class ScriptEditor:
    def __init__(self, page, original: Script | None, group_id: str | None):
        self.page = page
        self.desktop = page.desktop
        self.original = original
        groups = {None: UNGROUPED_NAME, **{group.id: group.name for group in page.service.config.groups}}
        self._group_keys = {group_id or "": label for group_id, label in groups.items()}
        with ui.dialog() as self.dialog, ui.card().classes("dialog-card script-editor"):
            ui.label("编辑脚本" if original else "添加脚本").classes("dialog-title")
            with ui.row().classes("field-grid"):
                self.name = ui.input("名称", value=original.name if original else "")
                self.name.props("outlined dense stack-label maxlength=60 autofocus").classes("field-grow")
                self.group = ui.select(
                    self._group_keys,
                    label="所属分组",
                    value=(original.group_id if original else group_id) or "",
                )
                self.group.props("outlined dense stack-label options-dense").classes("field-grow")

            current_mode = original.mode if original else DEFAULT_MODE
            other_mode = "shell" if WINDOWS else "cmd"
            modes = {key: name for key, name in MODES.items() if key != other_mode or key == current_mode}
            self.mode = ui.select(modes, label="类型", value=current_mode, on_change=self._show_mode)
            self.mode.props("outlined dense stack-label options-dense").classes("full-width")
            with ui.row().classes("path-field"):
                self.target = ui.input(MODES[current_mode], value=original.target if original else "")
                self.target.props("outlined dense stack-label").classes("field-grow")
                self.target_picker = self._picker(self.target, "选择脚本文件", script=True)
            if MACOS:
                with ui.column().classes("full-width gap-1") as self.admin_field:
                    self.admin = ui.checkbox(
                        "以管理员权限运行", value=bool(original and original.macos_admin),
                        on_change=self._show_admin,
                    ).props("dense")
                    self.admin_hint = ui.label(
                        "整条 Shell 命令将以管理员权限运行。需要验证时会打开 macOS 窗口。"
                    ).classes("dialog-message")
                    self.remove_sudo = ui.button("移除命令开头的 sudo", on_click=self._remove_sudo).props(
                        "flat dense no-caps"
                    ).classes("self-start")
                self.target.on_value_change(self._show_admin)
            self.arguments = ui.input(
                "文件参数",
                value=original.arguments if original else "",
                placeholder='例如 --name "带空格的参数"',
            )
            self.arguments.props("outlined dense stack-label").classes("full-width")
            with ui.row().classes("path-field") as self.python_field:
                self.python = ui.input(
                    "Python 解释器",
                    value=original.python_executable if original else "",
                    placeholder="留空自动查找",
                )
                self.python.props("outlined dense stack-label").classes("field-grow")
                self._picker(self.python, "选择 Python 解释器", file_types=("Python 解释器 (*.exe)",) if WINDOWS else ())
            with ui.row().classes("path-field"):
                self.cwd = ui.input("工作目录", value=original.cwd if original else "")
                self.cwd.props("outlined dense stack-label").classes("field-grow")
                self._picker(self.cwd, "选择工作目录", folder=True)

            with ui.row().classes("field-grid"):
                self.encoding = EncodingInput("正常输出编码", original.encoding if original else "auto")
                self.stderr = EncodingInput(
                    "错误输出编码", original.stderr_encoding if original else "", inherit=True
                )
            with ui.row().classes("form-checks"):
                self.pinned = ui.checkbox("置顶", value=bool(original and original.pinned)).props("dense")
                self.cmd_utf8 = ui.checkbox(
                    "CMD 启动时使用 UTF-8",
                    value=bool(original and original.cmd_utf8),
                ).props("dense")
            self.error = ui.label().classes("form-error").props("role=alert")
            with ui.row().classes("dialog-actions"):
                self.cancel = ui.button("取消", on_click=self.dialog.close).props("flat no-caps")
                self.save = ui.button("保存", on_click=self._save).props("unelevated no-caps")
        for field in (
            self.name,
            self.target,
            self.arguments,
            self.cwd,
            self.python,
            self.encoding.input,
            self.stderr.input,
        ):
            field.on("keydown.enter", self._save, js_handler=SUBMIT_ON_ENTER)
        self._show_mode()

    def _picker(self, field, label: str, *, folder: bool = False, script: bool = False, file_types=()):
        button = ui.button(
            icon="folder_open",
            on_click=partial(self._choose, field, folder, script, file_types),
        ).props(f'flat round dense aria-label="{label}"')
        button.tooltip(label)
        button.set_visibility(self.desktop is not None)
        return button

    async def _choose(self, field, folder: bool, script: bool, file_types) -> None:
        if self.desktop is None:
            return
        try:
            result = await self.desktop.choose_path(
                field.value or self.cwd.value,
                folder=folder,
                file_types=FILE_TYPES[self.mode.value] if script else file_types,
            )
            if result and not field.is_deleted:
                field.set_value(result)
        except Exception as exc:
            if not self.error.is_deleted:
                self.error.set_text(f"无法打开选择窗口。{exc}")

    def _show_mode(self) -> None:
        mode = self.mode.value
        is_file = mode in SCRIPT_FILE_SUFFIXES
        self.target.props(f'label="{"脚本文件" if is_file else MODES[mode]}"')
        self.target_picker.set_visibility(is_file and self.desktop is not None)
        self.arguments.set_visibility(is_file)
        self.python_field.set_visibility(mode == "python")
        self.cmd_utf8.set_visibility(WINDOWS and mode == "cmd")
        self.cwd.props(f'placeholder="{"留空使用脚本所在目录" if is_file else "留空使用用户主目录"}"')
        if MACOS:
            self._show_admin()

    def _show_admin(self) -> None:
        shell = self.mode.value == "shell"
        self.admin_field.set_visibility(shell)
        self.admin_hint.set_visibility(shell and self.admin.value)
        self.remove_sudo.set_visibility(shell and self.admin.value and bool(legacy_sudo_command(self.target.value)))

    def _remove_sudo(self) -> None:
        if command := legacy_sudo_command(self.target.value):
            self.target.set_value(command)

    def _script(self) -> Script:
        mode = self.mode.value
        return Script(
            self.original.id if self.original else uuid4().hex,
            self.name.value.strip(),
            mode,
            self.target.value.strip(),
            self.cwd.value.strip(),
            self.arguments.value.strip() if mode in SCRIPT_FILE_SUFFIXES else "",
            encoding=self.encoding.value(),
            stderr_encoding=self.stderr.value(),
            pinned=self.pinned.value,
            group_id=self.group.value or None,
            python_executable=self.python.value.strip() if mode == "python" else "",
            cmd_utf8=mode == "cmd" and self.cmd_utf8.value,
            python_io_encoding=self.original.python_io_encoding
            if self.original and mode == "python"
            else "utf8",
            macos_admin=mode == "shell" and (
                self.admin.value if MACOS else bool(self.original and self.original.macos_admin)
            ),
        )

    @staticmethod
    def _validate_paths(script: Script) -> None:
        if MACOS and script.macos_admin:
            validate_admin_command(script.target)
        script.validate_directory()
        script.validate_script_file()
        script.configured_python()

    async def _save(self) -> None:
        if not self.save.enabled:
            return
        self.save.disable()
        self.cancel.disable()
        self.dialog.props("persistent")
        self.error.set_text("")
        try:
            script = self._script()
            await asyncio.to_thread(self._validate_paths, script)
            await self.page.service.save_script(script, self.original)
            self.dialog.submit(script)
        except (OSError, ValueError) as exc:
            self.error.set_text(str(exc))
        finally:
            if not self.save.is_deleted:
                self.dialog.props(remove="persistent")
                self.cancel.enable()
                self.save.enable()

    async def open(self) -> Script | None:
        try:
            return await self.dialog
        finally:
            self.dialog.delete()


async def edit_group(page, original: ScriptGroup | None) -> ScriptGroup | None:
    async def save() -> None:
        if not action.enabled:
            return
        action.disable()
        cancel.disable()
        dialog.props("persistent")
        try:
            group = ScriptGroup(original.id if original else uuid4().hex, field.value.strip())
            await page.service.save_group(group, create=original is None)
            dialog.submit(group)
        except (OSError, ValueError) as exc:
            error.set_text(str(exc))
        finally:
            if not action.is_deleted:
                dialog.props(remove="persistent")
                cancel.enable()
                action.enable()

    title = "重命名分组" if original else "新建分组"
    with ui.dialog() as dialog, ui.card().classes("dialog-card"):
        ui.label(title).classes("dialog-title")
        field = ui.input(
            "分组名称", value=original.name if original else "", on_change=lambda: error.set_text("")
        )
        field.props(f"outlined dense stack-label autofocus maxlength={GROUP_NAME_LIMIT}").classes("full-width")
        field.on("keydown.enter", save, js_handler=SUBMIT_ON_ENTER)
        error = ui.label().classes("form-error").props("role=alert")
        with ui.row().classes("dialog-actions"):
            cancel = ui.button("取消", on_click=dialog.close).props("flat no-caps")
            action = ui.button("保存", on_click=save).props("unelevated no-caps")
    try:
        return await dialog
    finally:
        dialog.delete()


class EncodingEditor:
    def __init__(self, page, script_id, run):
        self.page = page
        self.script_id = script_id
        self.run = run
        self.revision = 0
        stdout, stderr = run.log_encodings()
        with ui.dialog() as self.dialog, ui.card().classes("dialog-card encoding-editor"):
            ui.label("切换日志编码").classes("dialog-title")
            with ui.row().classes("field-grid"):
                self.stdout = EncodingInput("正常输出编码", stdout, on_change=self._refresh)
                self.stderr = EncodingInput("错误输出编码", stderr, inherit=True, on_change=self._refresh)
            self.preview = LogView().classes("encoding-preview")
            self.remember = ui.checkbox("设为此脚本的默认日志编码").props("dense")
            self.error = ui.label().classes("form-error").props("role=alert")
            with ui.row().classes("dialog-actions"):
                self.cancel = ui.button("取消", on_click=self.dialog.close).props("flat no-caps")
                self.apply = ui.button("应用", on_click=self._apply).props("unelevated no-caps")
        for field in (self.stdout.input, self.stderr.input):
            field.on("keydown.enter", self._apply, js_handler=SUBMIT_ON_ENTER)

    async def _refresh(self) -> None:
        self.revision += 1
        revision = self.revision
        self.apply.disable()
        try:
            choices = self.stdout.value(), self.stderr.value()
            self.error.set_text("")
            sample, stop_notice = await asyncio.to_thread(self.run.read_log, choices)
        except (OSError, ValueError, LookupError) as exc:
            if revision == self.revision and not self.error.is_deleted:
                self.error.set_text(str(exc))
            return
        if revision == self.revision and not self.preview.is_deleted:
            self.preview.show(sample, reset=True, stop_notice=stop_notice)
            self.apply.enable()

    async def _apply(self) -> None:
        if not self.apply.enabled:
            return
        self.apply.disable()
        self.cancel.disable()
        self.dialog.props("persistent")
        try:
            choices = self.stdout.value(), self.stderr.value()
            await self.page.service.change_encoding(
                self.script_id, self.run, choices, remember=self.remember.value
            )
            self.dialog.submit(True)
        except (OSError, ValueError) as exc:
            self.error.set_text(str(exc))
        finally:
            if not self.apply.is_deleted:
                self.dialog.props(remove="persistent")
                self.cancel.enable()
                self.apply.enable()

    async def open(self) -> bool:
        try:
            ui.timer(0, self._refresh, once=True)
            return bool(await self.dialog)
        finally:
            self.dialog.delete()
