"""组装页面，并协调选择、脚本操作和局部更新。"""

import asyncio
import subprocess
from functools import partial
from pathlib import Path

from nicegui import background_tasks, events, ui

from .. import TITLE
from ..desktop import DesktopWindow
from ..directories import FILE_MANAGER_NAME, DirectoryTool, open_working_directory
from ..service import LauncherService
from ..system import PLATFORM
from .appearance import AppearanceControl
from .details import ScriptDetails
from .dialogs import EncodingEditor, ScriptEditor, confirm, edit_group
from .directory_settings import edit_directory_tools
from .sidebar import IDLE, ScriptSidebar

STYLE = Path(__file__).with_name("theme.css")
UPDATE_INTERVAL = 0.125


def register_page(service: LauncherService, desktop: DesktopWindow | None) -> None:
    @ui.page("/")
    def home() -> None:
        ui.add_css(STYLE)
        LauncherPage(service, desktop, AppearanceControl(service))


class LauncherPage:
    def __init__(
        self, service: LauncherService, desktop: DesktopWindow | None, appearance: AppearanceControl
    ):
        self.service = service
        self.desktop = desktop
        self.selected_id: str | None = None
        self._run = None
        self._log_revision = -1
        self._reading_logs = set()
        self._loading_directory_menu = False
        self._status_signature = ()
        self._config = service.config
        self._sidebar_revision = 0

        with ui.column().classes("launcher"):
            with ui.row().classes("launcher-header"):
                with ui.element("span").classes("launcher-mark"):
                    ui.icon("terminal")
                ui.label(TITLE).classes("launcher-title").props("role=heading aria-level=1")
                ui.button("外观", icon="palette", on_click=appearance.edit, color=None).props(
                    "flat dense no-caps"
                ).classes("appearance-button")
                self.tool_settings = ui.button(
                    "配置", icon="settings", on_click=self.edit_directory_tools, color=None
                ).props('flat dense no-caps aria-label="配置打开工具"').classes("appearance-button")
                self.add = (
                    ui.button("添加脚本", icon="add", on_click=self.add_script, color=None)
                    .props("unelevated dense no-caps")
                    .classes("accent-button")
                )
            if service.error:
                ui.label(service.error).classes("config-error").props("role=alert")
            with ui.element("main").classes("workspace"):
                self.sidebar = ScriptSidebar(self)
                self.details = ScriptDetails(self)

        self.add.set_enabled(not service.error)
        self.tool_settings.set_enabled(not service.error)
        self.sidebar.create.set_enabled(not service.error)
        self.rebuild_sidebar()
        ui.timer(UPDATE_INTERVAL, self._update)

    def search_changed(self, event: events.ValueChangeEventArguments) -> None:
        keyword = (event.value or "").strip().casefold()
        if keyword != self.sidebar.keyword:
            self.rebuild_sidebar()

    def rebuild_sidebar(self, *, preferred: str | None = None, keep_selection: bool = False) -> None:
        self._sidebar_revision += 1
        self._config = self.service.config
        keyword = (self.sidebar.search.value or "").strip().casefold()
        visible = self.sidebar.rebuild(self._config, keyword)
        desired = preferred or self.selected_id
        if keep_selection:
            available = desired is None or self.service.script(desired) is not None
        else:
            available = desired in self.sidebar.matching_ids
        if not available:
            desired = visible[0] if visible else None
        self.select(desired, update_details=True)

    def select(self, script_id: str | None, *, update_details: bool = False) -> None:
        previous = self.selected_id
        changed = script_id != previous
        self.selected_id = script_id
        if changed or update_details:
            self.details.show_script(self.service.script(script_id), self.service.config)
        if changed:
            self._run = None
            self._log_revision = -1
            self.details.show_log("", reset=True)
            if row := self.sidebar.rows.get(previous):
                row.select(False)
            if row := self.sidebar.rows.get(script_id):
                row.select(True)
            if self.service.run(script_id) is not None:
                background_tasks.create(self._update_log(), name="显示当前脚本的日志")
        self._update_status(force=update_details or changed)

    def _update_status(self, *, force: bool = False):
        views = self.service.run_views()
        state = tuple((key, view.status, view.running, view.has_output) for key, view in views.items())
        signature = (state, self.service.closing)
        if force or signature != self._status_signature:
            self._status_signature = signature
            closing = self.service.closing
            self.sidebar.update(views, self.selected_id, closing)
            self.details.update(
                views.get(self.selected_id, IDLE),
                self.selected_id is not None,
                bool(self._config.groups),
                closing,
            )
            if closing:
                self.add.disable()
                self.sidebar.create.disable()
        return views

    async def _update(self) -> None:
        if self.desktop is not None and not self.desktop.visible:
            return
        if self._config is not self.service.config:
            self.rebuild_sidebar()
        self._update_status()
        await self._update_log()

    async def _update_log(self) -> None:
        run = self.service.run(self.selected_id)
        if run is None or run in self._reading_logs:
            return
        revision = run.view().log_revision
        if run is self._run and revision == self._log_revision:
            return
        self._reading_logs.add(run)
        try:
            output, stop_notice = await asyncio.to_thread(run.read_log)
            if self.service.run(self.selected_id) is run and not self.details.log.is_deleted:
                self.details.show_log(output, reset=run is not self._run, stop_notice=stop_notice)
                self._run = run
                self._log_revision = revision
        finally:
            self._reading_logs.remove(run)

    def _reveal(self, script_id: str, group_id: str | None) -> None:
        self.sidebar.clear_search()
        self.sidebar.expand_group(group_id)
        self.rebuild_sidebar(preferred=script_id)
        if row := self.sidebar.rows.get(script_id):
            row.element.client.run_javascript(
                f'getHtmlElement({row.element.id})?.scrollIntoView({{block: "nearest"}})'
            )

    async def add_script(self, group_id: str | None = None) -> None:
        if self.service.closing or self.service.error:
            return
        if script := await ScriptEditor(self, None, group_id).open():
            self._reveal(script.id, script.group_id)

    async def edit_selected(self) -> None:
        await self.edit_script(self.selected_id)

    async def edit_script(self, script_id: str | None) -> None:
        script = self.service.script(script_id)
        if script is None or self.service.is_running(script.id) or self.service.closing:
            return
        if updated := await ScriptEditor(self, script, None).open():
            self._reveal(updated.id, updated.group_id)

    async def delete_selected(self) -> None:
        await self.delete_script(self.selected_id)

    async def delete_script(self, script_id: str | None) -> None:
        script = self.service.script(script_id)
        if script is None or self.service.is_running(script.id) or self.service.closing:
            return
        if await confirm("删除脚本", f"删除「{script.name}」的保存记录？", "删除脚本"):
            if await self._apply(self.service.delete_script, script.id):
                self.rebuild_sidebar()

    async def create_group(self) -> None:
        if await edit_group(self, None):
            self.sidebar.clear_search()
            self.rebuild_sidebar()

    async def edit_group(self, group_id: str) -> None:
        group = next((item for item in self._config.groups if item.id == group_id), None)
        if group is not None and await edit_group(self, group):
            self.rebuild_sidebar()

    async def delete_group(self, group_id: str) -> None:
        group = next((item for item in self._config.groups if item.id == group_id), None)
        if group is None:
            return
        count = sum(item.group_id == group_id for item in self._config.scripts)
        question = f"删除分组「{group.name}」？"
        if count:
            question += f"\n组内 {count} 个脚本会移到「未分组」。"
        if await confirm("删除分组", question, "删除分组"):
            selected = self.service.script(self.selected_id)
            if await self._apply(self.service.delete_group, group_id):
                if selected and selected.group_id == group_id:
                    self._reveal(selected.id, None)
                else:
                    self.rebuild_sidebar()

    async def move_script(self, script_id: str, group_id: str | None) -> None:
        if await self._apply(self.service.move_script, script_id, group_id):
            self._reveal(script_id, group_id)

    async def reorder_group(self, group_id: str, anchor_id: str, *, after: bool) -> None:
        try:
            await self.service.reorder_group(group_id, anchor_id, after=after, expected=self._config)
        except (OSError, ValueError) as exc:
            with self.sidebar.list.client:
                ui.notify(f"无法保存分组顺序。{exc}", type="negative", multi_line=True)
        self.rebuild_sidebar(keep_selection=True)

    async def reorder_script(self, script_id: str, anchor_id: str, *, after: bool) -> None:
        revision = self._sidebar_revision
        try:
            saved = await self.service.reorder_script(
                script_id, anchor_id, after=after, expected=self._config
            )
        except (OSError, ValueError) as exc:
            with self.sidebar.list.client:
                ui.notify(f"无法保存脚本顺序。{exc}", type="negative", multi_line=True)
            self.rebuild_sidebar(keep_selection=True)
            return
        if self._sidebar_revision == revision:
            self._config = saved
        else:
            # 保存期间搜索或折叠分组时，列表可能已按旧顺序重新创建。
            self.rebuild_sidebar(keep_selection=True)

    async def _apply(self, operation, *args) -> bool:
        try:
            await operation(*args)
        except (OSError, ValueError) as exc:
            ui.notify(str(exc), type="negative", multi_line=True)
            return False
        return True

    async def run_action(self, script_id: str, *, stop: bool) -> None:
        if stop:
            self.service.stop(script_id)
        else:
            try:
                if await self.service.start(script_id):
                    self.select(script_id)
                    self.details.show_log("", reset=True)
                    await self._update_log()
            except (OSError, RuntimeError) as exc:
                ui.notify(f"无法启动脚本。{exc}", type="negative", multi_line=True)
        self._update_status()

    def stop_selected(self) -> None:
        self.service.stop(self.selected_id)
        self._update_status()

    async def change_encoding(self) -> None:
        run = self.service.run(self.selected_id)
        if run is not None and run.view().has_output and not self.service.closing:
            if await EncodingEditor(self, self.selected_id, run).open():
                if self.service.run(self.selected_id) is run:
                    self._log_revision = -1

    async def edit_directory_tools(self) -> None:
        await edit_directory_tools(self.service, self.desktop)

    async def open_default_directory(self) -> None:
        script = self.service.script(self.selected_id)
        if script is None:
            return
        settings = self.service.config.directory_tools.get(PLATFORM)
        tool = settings.find(settings.default) if settings else None
        await self.open_directory(script.directory(), tool)

    async def toggle_directory_menu(self) -> None:
        menu = self.details.directory_menu
        if menu.value:
            menu.close()
            return
        script = self.service.script(self.selected_id)
        if script is None or self._loading_directory_menu:
            return

        self._loading_directory_menu = True
        try:
            settings = await self.service.get_directory_tools()
        finally:
            self._loading_directory_menu = False
        if script.id != self.selected_id or menu.is_deleted:
            return

        # 菜单按展开时的尺寸定位，先填入选项再显示。
        menu.clear()
        with menu:
            for tool_id, name in settings.names().items():
                label = f"{name}（默认）" if tool_id == settings.default else name
                ui.menu_item(label, partial(self.open_directory, script.directory(), settings.find(tool_id)))
            ui.separator()
            ui.menu_item("配置打开工具…", self.edit_directory_tools).set_enabled(not self.service.error)
        menu.open()

    async def open_directory(self, directory: Path, tool: DirectoryTool | None) -> None:
        if self.service.closing:
            return
        try:
            await asyncio.to_thread(open_working_directory, directory, tool)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            name = tool.name if tool else FILE_MANAGER_NAME
            ui.notify(f"无法使用 {name} 打开工作目录。\n{exc}", type="negative", multi_line=True)
