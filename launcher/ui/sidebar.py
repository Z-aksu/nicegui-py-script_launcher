"""搜索、分组和脚本行。由主页面提供操作回调。"""

import asyncio
from collections import Counter
from functools import partial

from nicegui import events, ui
from nicegui.element import Element

from ..config import UNGROUPED_NAME, LauncherConfig, Script
from ..process import RunView

IDLE = RunView("就绪", False, False, 0)
SORTABLE_OPTIONS = {"forceFallback": True, "fallbackOnBody": True, "fallbackTolerance": 5}
SORTABLE_GROUP = {"pull": False, "put": False}
GROUP_SORT_KEYS = """
    (event) => {
      if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      emit(event.key === 'ArrowUp' ? -1 : 1);
    }
"""
STATUS_COLORS = {
    "启动中": "pending",
    "运行中": "running",
    "停止中": "pending",
    "已完成": "running",
    "等待管理员授权": "running",
    "正在验证管理员权限": "running",
    "正在取消授权": "running",
    "授权已取消": "idle",
    "授权失败": "failed",
    "运行失败": "failed",
    "启动失败": "failed",
}


def set_status(label, status: str, *, short: bool = False) -> None:
    name = status.partition(" · ")[0]
    label.set_text(name if short else status)
    label.classes(
        replace=f"status status--{STATUS_COLORS.get(name, 'idle')}",
    )


def _menu_action(text: str, icon: str, callback=None, *, auto_close: bool = True):
    with ui.menu_item(on_click=callback, auto_close=auto_close) as item:
        with ui.item_section().props("avatar"):
            ui.icon(icon)
        ui.item_section(text)
    return item


class ScriptRow:
    def __init__(self, script: Script, sidebar, *, sortable: bool):
        page = sidebar.page
        self.running = False
        self._state = None
        self._selected = None
        select = partial(page.select, script.id)
        with ui.row().classes("script-row") as self.element:
            self.element.props["data-script-id"] = script.id
            if sortable:
                self.element.classes("script-row--sortable")
                handle = ui.icon("drag_indicator").classes("script-drag-handle")
                handle.props["title"] = "拖动排序，也可以聚焦脚本名称后按 Alt + ↑ / ↓"
            with ui.element("button").props("type=button").classes("script-select") as self.name:
                self.name.props["title"] = script.name
                if sortable:
                    self.name.props["aria-keyshortcuts"] = "Alt+ArrowUp Alt+ArrowDown"
                ui.label(f"★ {script.name}" if script.pinned else script.name).classes("script-name")
                self.status = ui.label().props('aria-live="off"')
            # 选中反馈在浏览器处理。Python 回调同步详情和任务状态。
            self.element.on(
                "click",
                select,
                js_handler=f"""
                (event) => {{
                  if (event.target.closest('.script-drag-handle, .script-action, .script-menu')) return;
                  const row = getHtmlElement({self.element.id});
                  if (!row) return;
                  const selected = row.closest('.script-list').querySelector('.selected');
                  if (selected && selected !== row) {{
                    selected.classList.remove('selected');
                    selected.querySelector('.script-select').setAttribute('aria-pressed', 'false');
                  }}
                  row.classList.add('selected');
                  row.querySelector('.script-select').setAttribute('aria-pressed', 'true');
                  emit();
                }}
            """,
            )
            self.action = (
                ui.button("运行", color=None).props("flat dense no-caps").classes("script-action")
            )
            self.action.on(
                "click",
                partial(self._act, page, script.id),
                js_handler="(event) => { if (event.detail <= 1) emit(); }",
            )
            with (
                ui.button(icon="more_horiz")
                .props('flat dense round aria-label="脚本操作" title="脚本操作"')
                .classes("script-menu")
            ) as self.menu_button:
                menu = ui.menu().props('anchor="bottom end" self="top end"').classes("script-action-menu")
                menu.on("before-show", partial(self._fill_action_menu, menu, page, script.id))
            # 用同一个按钮打开菜单，键盘、右键和直接点击共用位置与焦点。
            open_menu = f"getHtmlElement({self.menu_button.id})?.click()"
            self.name.on(
                "contextmenu.prevent",
                js_handler=f"() => requestAnimationFrame(() => {open_menu})",
            )
            self.name.on(
                "keydown",
                partial(sidebar.sort_with_keyboard, self.element),
                js_handler=f"""
                    (event) => {{
                      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {{
                        event.preventDefault();
                        {open_menu};
                      }} else if (event.altKey && ['ArrowUp', 'ArrowDown'].includes(event.key)
                          && event.currentTarget.hasAttribute('aria-keyshortcuts')) {{
                        event.preventDefault();
                        emit(event.key === 'ArrowUp' ? -1 : 1);
                      }}
                    }}
                """,
            )

    async def _act(self, page, script_id: str) -> None:
        await page.run_action(script_id, stop=self.running)

    @staticmethod
    def _fill_action_menu(menu, page, script_id: str) -> None:
        script = page.service.script(script_id)
        if script is None or page.service.closing:
            return
        run = page.service.run(script_id)
        view = run.view() if run else IDLE
        run_text, run_icon = ("停止", "stop") if view.running else ("运行", "play_arrow")
        targets = {group.id: group.name for group in page.service.config.groups}
        targets[None] = UNGROUPED_NAME
        targets.pop(script.group_id)
        menu.clear()
        with menu:
            _menu_action(run_text, run_icon, partial(page.run_action, script_id, stop=view.running)).set_enabled(
                view.status != "停止中"
            )
            _menu_action("编辑", "edit", partial(page.edit_script, script_id)).set_enabled(not view.running)
            move = _menu_action("移动到分组", "drive_file_move", auto_close=False)
            move.set_enabled(bool(targets))
            if targets:
                with move:
                    with ui.item_section().props("side"):
                        ui.icon("chevron_right")
                    with ui.menu().props('anchor="top end" self="top start" auto-close').classes(
                        "script-action-menu"
                    ):
                        for group_id, name in targets.items():
                            ui.menu_item(name, partial(page.move_script, script_id, group_id))
            ui.separator()
            delete = _menu_action("删除", "delete_outline", partial(page.delete_script, script_id))
            delete.classes("script-menu-delete").set_enabled(not view.running)

    def update(self, status: RunView, selected: bool, closing: bool) -> None:
        self.select(selected)
        state = (status.status, status.running, closing)
        if state == self._state:
            return
        self._state = state
        self.running = status.running
        set_status(self.status, status.status, short=True)
        self.action.set_text("停止" if self.running else "运行")
        self.action.classes(
            add="active-run" if self.running else "",
            remove="" if self.running else "active-run",
        )
        self.action.set_enabled(not closing and status.status != "停止中")
        self.menu_button.set_enabled(not closing)

    def select(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self.name.props(f"aria-pressed={str(selected).lower()}")
        self.element.classes(add="selected" if selected else "", remove="" if selected else "selected")


class ScriptSidebar:
    def __init__(self, page):
        self.page = page
        self.collapsed: set[str | None] = set()
        self.search_collapsed: set[str | None] = set()
        self.keyword = ""
        self.matching_ids: set[str] = set()
        self.rows: dict[str, ScriptRow] = {}
        self.group_toggles: dict[str, Element] = {}
        self.counts = {}
        self._last_counts = {}
        self._group_by_script: dict[str, str | None] = {}
        self._totals = Counter()
        self._sort_lock = asyncio.Lock()
        with ui.column().classes("script-sidebar"):
            with ui.row().classes("sidebar-heading"):
                ui.label("脚本").classes("sidebar-title")
                self.summary = ui.label().classes("sidebar-summary")
                self.create = (
                    ui.button("分组", icon="add", on_click=page.create_group, color=None)
                    .props("flat dense no-caps")
                    .classes("create-group")
                )
            with ui.row().classes("search-row"):
                self.search = ui.input(placeholder="搜索名称或命令", on_change=page.search_changed)
                self.search.props('outlined dense clearable aria-label="搜索名称或命令"')
                self.search.classes("search-input")
                with self.search.add_slot("prepend"):
                    ui.icon("search")
            self.list = ui.column().classes("script-list")

    def clear_search(self) -> None:
        self.search.set_value("")

    def expand_group(self, group_id: str | None) -> None:
        self.collapsed.discard(group_id)

    def rebuild(self, config: LauncherConfig, keyword: str) -> list[str]:
        if keyword != self.keyword:
            self.search_collapsed.clear()
        self.keyword = keyword
        matches: dict[str | None, list[Script]] = {group.id: [] for group in config.groups}
        matches[None] = []
        self.collapsed.intersection_update(matches)

        self._group_by_script = {script.id: script.group_id for script in config.scripts}
        self._totals = Counter(self._group_by_script.values())
        for script in config.scripts:
            if keyword in f"{script.name} {script.target} {script.arguments}".casefold():
                matches[script.group_id].append(script)

        self.list.clear()
        self.rows.clear()
        self.group_toggles.clear()
        self.counts.clear()
        self._last_counts.clear()
        self.matching_ids = {script.id for scripts in matches.values() for script in scripts}
        with self.list:
            groups = [group for group in config.groups if matches[group.id] or not keyword]
            if groups:
                sortable = len(groups) > 1 and self._can_sort_groups()
                with ui.column().classes("group-order") as order:
                    for index, group in enumerate(groups):
                        self._add_group(
                            group.id, group.name, matches[group.id], sortable=sortable,
                            can_move_up=index > 0, can_move_down=index < len(groups) - 1,
                        )
                if sortable:
                    order.make_sortable(
                        {**SORTABLE_OPTIONS, "fallbackClass": "group-drag-preview", "invertSwap": True},
                        handle=".group-drag-handle",
                        group=SORTABLE_GROUP,
                        animation=0.12,
                        ghost_class="group-drag-placeholder",
                        on_end=partial(self._drop_order, self._save_group_order),
                    )
            if matches[None]:
                self._add_group(None, UNGROUPED_NAME, matches[None])
            if not self.counts:
                message = "没有匹配的脚本" if keyword else "点击「添加脚本」创建第一个运行按钮"
                ui.label(message).classes("list-empty")
        return list(self.rows)

    def _add_group(
        self, group_id: str | None, name: str, scripts: list[Script], *,
        sortable: bool = False, can_move_up: bool = False, can_move_down: bool = False,
    ) -> None:
        collapsed = self.search_collapsed if self.keyword else self.collapsed
        expanded = group_id not in collapsed
        available = not (self.page.service.error or self.page.service.closing)
        with ui.column().classes("script-group") as section:
            section.props["data-group-id"] = group_id
            with ui.row().classes("group-header"):
                if sortable:
                    handle = ui.icon("drag_indicator").classes("group-drag-handle")
                    handle.props["title"] = "拖动分组，也可以聚焦组名后按 Alt + ↑ / ↓"
                else:
                    ui.element("span").classes("group-handle-spacer").props('aria-hidden="true"')
                toggle = ui.button(name, icon="expand_more" if expanded else "chevron_right", color=None)
                toggle.props("flat dense no-caps align=left").classes("group-toggle")
                toggle.props(f"aria-expanded={str(expanded).lower()}")
                if group_id is not None:
                    self.group_toggles[group_id] = toggle
                if sortable:
                    toggle.props["aria-keyshortcuts"] = "Alt+ArrowUp Alt+ArrowDown"
                    toggle.on("keydown", partial(self._sort_group_with_keyboard, section), js_handler=GROUP_SORT_KEYS)
                self.counts[group_id] = ui.label().classes("group-count")
                add = (
                    ui.button(icon="add", on_click=partial(self.page.add_script, group_id), color=None)
                    .classes("group-add")
                    .props('flat dense round aria-label="在本组添加脚本"')
                    .tooltip("在本组添加脚本")
                )
                add.set_enabled(available)
                if group_id is not None:
                    with ui.button(icon="more_horiz", color=None).props(
                        'flat dense round aria-label="分组操作"'
                    ).classes("group-menu") as button:
                        button.set_enabled(available)
                        with ui.menu():
                            if sortable:
                                ui.menu_item("上移一组", partial(self._move_group, section, -1)).set_enabled(can_move_up)
                                ui.menu_item("下移一组", partial(self._move_group, section, 1)).set_enabled(can_move_down)
                                ui.separator()
                            ui.menu_item("重命名", partial(self.page.edit_group, group_id))
                            ui.menu_item("删除分组", partial(self.page.delete_group, group_id))
            if expanded:
                self._add_script_order([script for script in scripts if script.pinned])
                self._add_script_order([script for script in scripts if not script.pinned])
            toggle.on_click(partial(self._toggle, group_id, collapsed))

    def _can_sort_groups(self) -> bool:
        return not (self.keyword or self.page.service.closing or self.page.service.error)

    def _sort_group_with_keyboard(self, section: Element, event: events.GenericEventArguments):
        if event.args in (-1, 1):
            return self._move_group(section, event.args)
        return None

    def _move_group(self, section: Element, offset: int):
        if section.is_deleted or not self._can_sort_groups():
            return None
        siblings = section.parent_slot.children
        target = siblings.index(section) + offset
        if 0 <= target < len(siblings):
            return self._save_group_order(section, siblings[target], after=offset > 0, restore_focus=True)
        return None

    async def _save_group_order(
        self, section: Element, anchor: Element, *, after: bool, restore_focus: bool = False,
    ) -> None:
        async with self._sort_lock:
            if section.is_deleted or anchor.is_deleted:
                return
            if not self._can_sort_groups():
                self.page.rebuild_sidebar(keep_selection=True)
                return
            group_id = section.props["data-group-id"]
            await self.page.reorder_group(group_id, anchor.props["data-group-id"], after=after)
            if restore_focus and (toggle := self.group_toggles.get(group_id)):
                toggle.client.run_javascript(
                    f"""if (document.activeElement === document.body)
                        getHtmlElement({toggle.id})?.focus()"""
                )

    def _add_script_order(self, scripts: list[Script]) -> None:
        if not scripts:
            return
        sortable = len(scripts) > 1 and not (self.keyword or self.page.service.closing)
        with ui.column().classes("script-order") as order:
            for script in scripts:
                self.rows[script.id] = ScriptRow(script, self, sortable=sortable)
        if sortable:
            order.make_sortable(
                SORTABLE_OPTIONS,
                handle=".script-drag-handle",
                group=SORTABLE_GROUP,
                animation=0.12,
                ghost_class="script-drag-placeholder",
                on_end=partial(self._drop_order, self._save_order),
            )

    def _drop_order(self, save, event: events.SortableEventArguments):
        if event.old_index == event.new_index:
            return None
        # NiceGUI 在回调前已更新子元素顺序，从新位置找相邻的锚点。
        after = event.new_index > event.old_index
        siblings = event.target.default_slot.children
        anchor_index = event.new_index - 1 if after else event.new_index + 1
        if (
            event.source is not event.target
            or not 0 <= event.new_index < len(siblings)
            or siblings[event.new_index] is not event.item
            or not 0 <= anchor_index < len(siblings)
        ):
            self.page.rebuild_sidebar(keep_selection=True)
            return None
        anchor = siblings[anchor_index]
        return save(event.item, anchor, after=after)

    def sort_with_keyboard(self, row: Element, event: events.GenericEventArguments):
        if event.args not in (-1, 1) or self.keyword or self.page.service.closing:
            return None
        siblings = row.parent_slot.children
        target = siblings.index(row) + event.args
        if not 0 <= target < len(siblings):
            return None
        anchor = siblings[target]
        row.move(target_index=target)
        return self._save_order(row, anchor, after=event.args > 0, keyboard=True)

    async def _save_order(
        self, row: Element, anchor: Element, *, after: bool, keyboard: bool = False
    ) -> None:
        async with self._sort_lock:
            # 搜索、分组切换或上次保存失败可能已经重新创建了这些行。
            if row.is_deleted or anchor.is_deleted:
                return
            script_id = row.props["data-script-id"]
            await self.page.reorder_script(script_id, anchor.props["data-script-id"], after=after)
            if keyboard and (current := self.rows.get(script_id)):
                current.name.client.run_javascript(
                    f"""if (document.activeElement === document.body)
                        getHtmlElement({current.name.id})?.focus({{preventScroll: true}})"""
                )

    def _toggle(self, group_id, collapsed) -> None:
        if group_id in collapsed:
            collapsed.remove(group_id)
        else:
            collapsed.add(group_id)
        self.page.rebuild_sidebar(keep_selection=True)

    def update(self, views: dict[str, RunView], selected: str | None, closing: bool) -> None:
        running = Counter(
            self._group_by_script[script_id]
            for script_id, view in views.items()
            if view.running and script_id in self._group_by_script
        )
        total = len(self._group_by_script)
        self.summary.set_text(
            f"{total} 个" if not running else f"{sum(running.values())} 个运行中 · {total} 个"
        )
        for group_id, label in self.counts.items():
            value = f"{running[group_id]} / {self._totals[group_id]}"
            if self._last_counts.get(group_id) != value:
                self._last_counts[group_id] = value
                label.set_text(value)
        for script_id, row in self.rows.items():
            row.update(views.get(script_id, IDLE), script_id == selected, closing)
