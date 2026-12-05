"""选中脚本的详情、任务状态和日志。"""

from functools import partial

from nicegui import events, ui

from ..config import UNGROUPED_NAME, LauncherConfig, Script
from ..process import RunView
from .dialogs import MODES
from .log_view import LogView
from .sidebar import set_status


class ScriptDetails:
    def __init__(self, page):
        self.page = page
        self._state = None
        with ui.column().classes("details"):
            with ui.column().classes("detail-card"):
                with ui.row().classes("detail-heading"):
                    with ui.row().classes("detail-identity"):
                        self.name = (
                            ui.label("请选择脚本").classes("detail-title").props("role=heading aria-level=2")
                        )
                        self.mode = ui.label().classes("type-label")
                    self.status = ui.label().props("role=status")
                with ui.column().classes("detail-content") as self.content:
                    with ui.row().classes("detail-field"):
                        ui.label("启动命令").classes("detail-caption")
                        self.command = ui.label().classes("command-preview")
                    with ui.row().classes("detail-field"):
                        ui.label("工作目录").classes("detail-caption")
                        self.directory = ui.label().classes("directory-value")
                        with ui.button_group().props("flat").classes("directory-open-actions"):
                            self.open_directory = ui.button("打开", on_click=page.open_default_directory, color=None).props(
                                "flat dense no-caps"
                            )
                            with ui.button(icon="expand_more", on_click=page.toggle_directory_menu, color=None).props(
                                'flat dense aria-label="打开方式" aria-haspopup="menu"'
                            ) as self.open_options:
                                self.directory_menu = ui.menu().props(
                                    'no-parent-event anchor="bottom end" self="top end"'
                                ).classes("directory-menu")
                    with ui.row().classes("detail-actions"):
                        with (
                            ui.button("分组", color=None)
                            .props("flat dense no-caps icon-right=expand_more")
                            .classes("detail-group")
                        ) as self.group:
                            self.group_menu = ui.menu()
                        self.stop = (
                            ui.button("停止", on_click=page.stop_selected, color=None)
                            .props("flat dense no-caps")
                            .classes("stop-button")
                        )
                        self.edit = ui.button("编辑", on_click=page.edit_selected, color=None)
                        self.edit.props("flat dense no-caps")
                        self.delete = (
                            ui.button("删除", on_click=page.delete_selected, color=None)
                            .props("flat dense no-caps")
                            .classes("delete-button")
                        )
            with ui.column().classes("terminal"):
                with ui.row().classes("terminal-heading"):
                    ui.icon("terminal").classes("terminal-icon")
                    ui.label("运行日志").classes("terminal-title").props("role=heading aria-level=2")
                    self.encoding = ui.button(
                        "切换日志编码", on_click=page.change_encoding, color="grey-2"
                    ).props("flat dense no-caps")
                    self.copy = ui.button("复制日志", color="grey-2").props(
                        "flat dense no-caps"
                    )
                self.log = LogView()
                self.copy.on(
                    "click",
                    self._copied,
                    js_handler=f"""
                    async () => {{
                      try {{
                        const text = getHtmlElement({self.log.id}).textContent;
                        await navigator.clipboard.writeText(text);
                        emit(true);
                      }} catch {{
                        emit(false);
                      }}
                    }}
                """,
                )

    def show_script(self, script: Script | None, config: LauncherConfig) -> None:
        self.content.set_visibility(script is not None)
        self.mode.set_visibility(script is not None)
        self.name.set_text(script.name if script else "请选择脚本")
        self.name.props.set_optional("title", script.name if script else None)
        if script is None:
            self.group_menu.clear()
            return

        self.mode.set_text(MODES[script.mode] + (" · 管理员权限" if script.macos_admin else ""))
        self.command.set_text(script.command_preview())
        self.directory.set_text(str(script.directory()))
        groups = {None: UNGROUPED_NAME, **{item.id: item.name for item in config.groups}}
        group_label = f"分组 · {groups[script.group_id]}"
        self.group.set_text(group_label)
        self.group.props["title"] = group_label
        self.group_menu.clear()
        with self.group_menu:
            for group_id, name in groups.items():
                item = ui.menu_item(name, partial(self.page.move_script, script.id, group_id))
                item.set_enabled(group_id != script.group_id)

    def update(self, view: RunView, has_script: bool, has_groups: bool, closing: bool) -> None:
        state = (view.status, view.running, view.has_output, has_script, has_groups, closing)
        if self._state == state:
            return
        self._state = state
        self.status.set_visibility(has_script)
        set_status(self.status, view.status)
        available = has_script and not closing
        self.open_directory.set_enabled(available)
        self.open_options.set_enabled(available)
        self.group.set_enabled(available and has_groups)
        self.stop.set_enabled(available and view.running and view.status != "停止中")
        self.edit.set_enabled(available and not view.running)
        self.delete.set_enabled(available and not view.running)
        self.encoding.set_enabled(available and view.has_output)

    def show_log(self, text: str, *, reset: bool = False, stop_notice: str = "") -> None:
        self.log.show(text, reset=reset, stop_notice=stop_notice)
        enabled = bool(self.log.text)
        if self.copy.enabled != enabled:
            self.copy.set_enabled(enabled)

    @staticmethod
    def _copied(event: events.GenericEventArguments) -> None:
        if event.args:
            ui.notify("已复制日志")
        else:
            ui.notify("复制失败，请选中日志文本后按 Ctrl+C。", type="negative")
