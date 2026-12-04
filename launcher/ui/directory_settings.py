"""编辑当前系统的工作目录打开工具。"""

import asyncio
from functools import partial
from uuid import uuid4

from nicegui import ui

from ..directories import FILE_MANAGER, FILE_MANAGER_NAME, DirectoryTool, DirectoryTools
from ..system import MACOS, WINDOWS


async def edit_directory_tools(service, desktop) -> None:
    original = await service.get_directory_tools()
    tools = {tool.id: tool for tool in original.tools}

    def render_tools() -> None:
        default.set_options({FILE_MANAGER: FILE_MANAGER_NAME, **{key: tool.name for key, tool in tools.items()}})
        rows.clear()
        with rows:
            for tool in tools.values():
                with ui.row().classes("tool-settings-row"):
                    with ui.column().classes("tool-settings-info"):
                        ui.label(tool.name).classes("tool-settings-name")
                        ui.label(tool.executable).classes("tool-settings-path")
                    ui.button("编辑", on_click=partial(edit, tool)).props("flat dense no-caps")
                    ui.button("删除", on_click=partial(remove, tool.id), color="negative").props("flat dense no-caps")
            if not tools:
                ui.label("还没有添加打开工具。").classes("tool-settings-hint")

    async def edit(tool: DirectoryTool | None = None) -> None:
        result = await _edit_tool(desktop, tool)
        if result is not None and not dialog.is_deleted:
            tools[result.id] = result
            render_tools()

    def remove(tool_id: str) -> None:
        if default.value == tool_id:
            default.set_value(FILE_MANAGER)
        del tools[tool_id]
        render_tools()

    async def save() -> None:
        if not apply.enabled:
            return
        apply.disable()
        cancel.disable()
        dialog.props("persistent")
        try:
            await service.save_directory_tools(DirectoryTools(tuple(tools.values()), default.value), original)
            dialog.submit(True)
        except (OSError, ValueError) as exc:
            error.set_text(str(exc))
        finally:
            if not dialog.is_deleted:
                apply.enable()
                cancel.enable()
                dialog.props(remove="persistent")

    with ui.dialog() as dialog, ui.card().classes("dialog-card tool-settings"):
        ui.label("配置打开工具").classes("dialog-title").props("role=heading aria-level=2")
        with ui.row().classes("tool-settings-heading"):
            default = ui.select(original.names(), value=original.default, label="默认打开方式")
            default.props("outlined dense stack-label options-dense").classes("field-grow")
            ui.button("添加工具", icon="add", on_click=edit).props("outline no-caps")
        rows = ui.column().classes("tool-settings-list")
        error = ui.label().classes("form-error").props("role=alert")
        with ui.row().classes("dialog-actions"):
            cancel = ui.button("取消", on_click=dialog.close).props("flat no-caps")
            apply = ui.button("保存", on_click=save, color=None).props("unelevated no-caps").classes("accent-button")
        render_tools()
    try:
        await dialog
    finally:
        dialog.delete()


async def _edit_tool(desktop, original: DirectoryTool | None) -> DirectoryTool | None:
    async def browse() -> None:
        try:
            file_types = ("应用程序 (*.exe)",) if WINDOWS else ()
            initial = path.value or ("/Applications" if MACOS else "")
            selection = await desktop.choose_path(initial, file_types=file_types)
            if selection and not path.is_deleted:
                path.set_value(selection)
        except Exception as exc:
            if not error.is_deleted:
                error.set_text(f"无法选择启动程序。{exc}")

    async def apply_tool() -> None:
        if not apply.enabled:
            return
        apply.disable()
        try:
            tool = DirectoryTool(
                original.id if original else uuid4().hex,
                name.value.strip(), path.value.strip(), arguments.value.strip(), pass_directory.value,
            )
            await asyncio.to_thread(tool.program)
            if not dialog.is_deleted:
                dialog.submit(tool)
        except (OSError, ValueError) as exc:
            if not error.is_deleted:
                error.set_text(str(exc))
        finally:
            if not apply.is_deleted:
                apply.enable()

    with ui.dialog() as dialog, ui.card().classes("dialog-card tool-settings"):
        ui.label("编辑打开工具" if original else "添加打开工具").classes("dialog-title")
        name = ui.input("工具名称", value=original.name if original else "", placeholder="例如 Zed").props(
            "outlined dense stack-label maxlength=60 autofocus"
        ).classes("full-width")
        with ui.row().classes("path-field"):
            path = ui.input(
                "启动文件路径", value=original.executable if original else "",
                placeholder="应用程序 .app 或可执行文件的完整路径" if MACOS else "启动程序的完整路径",
            ).props("outlined dense stack-label").classes("field-grow")
            if desktop is not None:
                ui.button(icon="folder_open", on_click=browse).props(
                    'flat dense round aria-label="选择启动文件"'
                ).tooltip("选择启动文件")
        arguments = ui.input("启动参数（可选）", value=original.arguments if original else "").props(
            "outlined dense stack-label"
        ).classes("full-width")
        pass_directory = ui.checkbox("将工作目录作为参数传入", value=original.pass_directory if original else True)
        error = ui.label().classes("form-error").props("role=alert")
        with ui.row().classes("dialog-actions"):
            ui.button("取消", on_click=dialog.close).props("flat no-caps")
            apply = ui.button("确定", on_click=apply_tool, color=None).props("unelevated no-caps").classes("accent-button")
    try:
        return await dialog
    finally:
        dialog.delete()
