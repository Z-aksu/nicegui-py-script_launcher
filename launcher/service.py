"""脚本和分组操作。保存成功后才发布新配置。"""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .config import LauncherConfig, Script, ScriptGroup, ScriptStore
from .directories import DirectoryTools, detected_tools
from .process import TaskRun
from .system import PLATFORM


def load_config(store: ScriptStore, legacy_path: Path | None) -> LauncherConfig:
    """首次运行时复制旧配置。格式错误由界面报告，保留原始文件。"""
    if legacy_path is not None and not store.path.exists() and legacy_path.exists():
        config = ScriptStore(legacy_path).load()
        store.save(config.scripts, config.groups, appearance=config.appearance, directory_tools=config.directory_tools)
        return config
    return store.load()


class LauncherService:
    """在服务器事件循环中管理配置和任务，任务自行处理进程 I/O。"""

    def __init__(self, store: ScriptStore, legacy_path: Path | None = None):
        self.store = store
        self.error = ""
        try:
            self.config = load_config(store, legacy_path)
        except (OSError, ValueError, TypeError) as exc:
            self.config = LauncherConfig([], [])
            self.error = f"读取配置失败。请检查配置后重启。\n{store.path}\n\n{exc}"
        self._save_lock = asyncio.Lock()
        self._runs: dict[str, TaskRun] = {}
        self.closing = False

    def script(self, script_id: str | None) -> Script | None:
        return next((script for script in self.config.scripts if script.id == script_id), None)

    def run(self, script_id: str | None) -> TaskRun | None:
        return self._runs.get(script_id) if script_id is not None else None

    def run_views(self):
        return {script_id: run.view() for script_id, run in self._runs.items()}

    async def start(self, script_id: str) -> bool:
        async with self._save_lock:
            script = self.script(script_id)
            if self.closing or self.error or script is None or self.is_running(script_id):
                return False
            run = TaskRun(script)
            run.start()
            self._runs[script_id] = run
            return True

    def stop(self, script_id: str | None) -> None:
        if run := self.run(script_id):
            run.stop()

    def is_running(self, script_id: str) -> bool:
        run = self.run(script_id)
        return run is not None and run.is_running()

    def has_active_runs(self) -> bool:
        return any(run.is_running() for run in self._runs.values())

    async def shutdown(self) -> None:
        self.closing = True
        for run in self._runs.values():
            run.stop()
        # 已开始的配置写入结束后再退出。
        async with self._save_lock:
            pass
        while self.has_active_runs():
            await asyncio.sleep(0.05)

    async def _change(self, update: Callable[[LauncherConfig], LauncherConfig]) -> LauncherConfig:
        async with self._save_lock:
            if self.error or self.closing:
                raise ValueError("当前无法修改配置。")
            config = update(self.config)
            if config != self.config:
                await self._commit(config)
            return self.config

    async def _commit(self, config: LauncherConfig) -> None:
        """持锁等待写入。即使页面操作被取消，也同步已经落盘的配置。"""
        save = asyncio.create_task(
            asyncio.to_thread(
                self.store.save,
                config.scripts,
                config.groups,
                appearance=config.appearance,
                directory_tools=config.directory_tools,
            )
        )
        try:
            await asyncio.shield(save)
        except asyncio.CancelledError:
            await save
            self.config = config
            raise
        self.config = config

    async def save_appearance(self, appearance: dict) -> None:
        await self._change(lambda config: replace(config, appearance=appearance))

    async def get_directory_tools(self) -> DirectoryTools:
        configured = self.config.directory_tools.get(PLATFORM)
        if configured is not None:
            return configured
        detected = await asyncio.to_thread(detected_tools)
        return self.config.directory_tools.get(PLATFORM, detected)

    async def save_directory_tools(self, settings: DirectoryTools, original: DirectoryTools) -> None:
        def update(config: LauncherConfig) -> LauncherConfig:
            current = config.directory_tools.get(PLATFORM)
            if current is not None and current != original:
                raise ValueError("打开工具已被修改，请重新打开配置。")
            return replace(config, directory_tools={**config.directory_tools, PLATFORM: settings})

        await self._change(update)

    def _editable_script(self, script_id: str) -> Script:
        script = self.script(script_id)
        if script is None:
            raise ValueError("脚本已删除。")
        if self.is_running(script_id):
            raise ValueError("请先停止此脚本。")
        return script

    async def save_script(self, script: Script, previous: Script | None) -> None:
        def update(config: LauncherConfig) -> LauncherConfig:
            if previous is None:
                return replace(config, scripts=[*config.scripts, script])
            if self._editable_script(previous.id) != previous:
                raise ValueError("脚本已修改。请重新打开编辑窗口。")
            return replace(
                config, scripts=[script if item.id == script.id else item for item in config.scripts]
            )

        await self._change(update)

    async def delete_script(self, script_id: str) -> None:
        async with self._save_lock:
            if self.error or self.closing:
                raise ValueError("当前无法修改配置。")
            self._editable_script(script_id)
            scripts = [item for item in self.config.scripts if item.id != script_id]
            config = replace(self.config, scripts=scripts)
            try:
                await self._commit(config)
            finally:
                if self.config is config:
                    self._runs.pop(script_id, None)

    async def save_group(self, group: ScriptGroup, *, create: bool) -> None:
        def update(config: LauncherConfig) -> LauncherConfig:
            if create:
                return replace(config, groups=[*config.groups, group])
            if not any(item.id == group.id for item in config.groups):
                raise ValueError("分组已删除。")
            return replace(config, groups=[group if item.id == group.id else item for item in config.groups])

        await self._change(update)

    async def delete_group(self, group_id: str) -> None:
        def update(config: LauncherConfig) -> LauncherConfig:
            groups = [group for group in config.groups if group.id != group_id]
            scripts = [
                replace(script, group_id=None) if script.group_id == group_id else script
                for script in config.scripts
            ]
            return replace(config, scripts=scripts, groups=groups)

        await self._change(update)

    async def reorder_group(
        self, group_id: str, anchor_id: str, *, after: bool, expected: LauncherConfig
    ) -> LauncherConfig:
        def update(config: LauncherConfig) -> LauncherConfig:
            if config is not expected:
                raise ValueError("分组列表已更新，请重试。")
            groups_by_id = {group.id: group for group in config.groups}
            group, anchor = groups_by_id.get(group_id), groups_by_id.get(anchor_id)
            if group is None or anchor is None:
                raise ValueError("分组不存在。")
            if group == anchor:
                return config

            groups = config.groups.copy()
            groups.remove(group)
            groups.insert(groups.index(anchor) + int(after), group)
            return replace(config, groups=groups)

        return await self._change(update)

    async def move_script(self, script_id: str, group_id: str | None) -> None:
        def update(config: LauncherConfig) -> LauncherConfig:
            if self.script(script_id) is None:
                raise ValueError("脚本已删除。")
            scripts = [
                replace(script, group_id=group_id) if script.id == script_id else script
                for script in config.scripts
            ]
            return replace(config, scripts=scripts)

        await self._change(update)

    async def reorder_script(
        self, script_id: str, anchor_id: str, *, after: bool, expected: LauncherConfig
    ) -> LauncherConfig:
        """将脚本插到同组、同置顶状态的目标前后。"""
        def update(config: LauncherConfig) -> LauncherConfig:
            if config is not expected:
                raise ValueError("脚本列表已更新，请重试。")
            script = self.script(script_id)
            anchor = self.script(anchor_id)
            if script is None or anchor is None:
                raise ValueError("脚本已删除。")
            if script.group_id != anchor.group_id or script.pinned != anchor.pinned:
                raise ValueError("只能在同一分组内分别排序置顶脚本和普通脚本。")
            if script_id == anchor_id:
                return config

            # 保留其他分组和另一类置顶状态在配置文件中的位置。
            positions = [
                index
                for index, item in enumerate(config.scripts)
                if item.group_id == script.group_id and item.pinned == script.pinned
            ]
            ordered = [config.scripts[index] for index in positions]
            ordered.remove(script)
            ordered.insert(ordered.index(anchor) + int(after), script)
            scripts = config.scripts.copy()
            for position, item in zip(positions, ordered, strict=True):
                scripts[position] = item
            return replace(config, scripts=scripts)

        return await self._change(update)

    async def change_encoding(
        self,
        script_id: str,
        run: TaskRun,
        encodings: tuple[str, str],
        *,
        remember: bool,
    ) -> None:
        async with self._save_lock:
            if self.closing or self.run(script_id) is not run:
                raise ValueError("这次运行已被替换。")
            if remember:
                if self.error:
                    raise ValueError("当前无法修改配置。")
                scripts = [
                    replace(script, encoding=encodings[0], stderr_encoding=encodings[1])
                    if script.id == script_id
                    else script
                    for script in self.config.scripts
                ]
                await self._commit(replace(self.config, scripts=scripts))
            run.set_log_encodings(encodings)
