"""配置迁移、分组规则和任务生命周期的回归测试。"""

import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from launcher.config import Script, ScriptGroup, ScriptStore
from launcher.directories import FILE_MANAGER, DirectoryTool, DirectoryTools
from launcher.service import LauncherService
from launcher.system import PLATFORM


class LauncherServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = ScriptStore(self.root / "new" / "scripts.json")

    def script(self, script_id, **changes):
        return replace(Script(script_id, script_id, "cmd", "echo ready", str(self.root)), **changes)

    async def test_legacy_config_is_copied_once(self):
        legacy = self.root / "old.json"
        old_data = json.dumps(
            {
                "version": 1,
                "scripts": [{"id": "old", "name": "旧脚本", "mode": "cmd", "target": "echo ok"}],
            }
        )
        legacy.write_text(old_data, encoding="utf8")
        service = LauncherService(self.store, legacy)
        self.assertFalse(service.error)
        self.assertEqual(service.config.scripts[0].id, "old")
        self.assertTrue(service.config.scripts[0].cmd_utf8)
        await service.save_script(self.script("new"), None)

        self.assertEqual(legacy.read_text(encoding="utf8"), old_data)
        self.assertEqual(LauncherService(self.store, legacy).config, service.config)

    async def test_invalid_legacy_config_is_reported_without_writing(self):
        legacy = self.root / "old.json"
        legacy.write_text("{", encoding="utf8")
        service = LauncherService(self.store, legacy)
        self.assertIn("读取配置失败", service.error)
        self.assertFalse(self.store.path.exists())
        self.assertFalse(await service.start("old"))

    async def test_reorder_preserves_group_and_pin_boundaries(self):
        group = ScriptGroup("dev", "开发")
        first = self.script("one", group_id=group.id, pinned=True)
        second = self.script("two", group_id=group.id, pinned=True)
        third = self.script("three", group_id=group.id, pinned=True)
        normal = self.script("normal", group_id=group.id)
        outside = self.script("outside", pinned=True)
        self.store.save([first, outside, normal, second, third], [group])
        service = LauncherService(self.store)
        await service.reorder_script(first.id, third.id, after=True, expected=service.config)
        self.assertEqual(self.store.load().scripts, [second, outside, normal, third, first])
        await service.reorder_script(first.id, second.id, after=False, expected=service.config)
        self.assertEqual(self.store.load().scripts, [first, outside, normal, second, third])
        for anchor in (outside, normal):
            with self.assertRaisesRegex(ValueError, "同一分组"):
                await service.reorder_script(first.id, anchor.id, after=True, expected=service.config)
        await service.delete_group(group.id)
        self.assertEqual([item.group_id for item in self.store.load().scripts], [None] * 5)

    async def test_reorder_rejects_stale_view_and_preserves_order_on_write_failure(self):
        self.store.save([self.script("first"), self.script("second")])
        service = LauncherService(self.store)
        outdated = service.config
        await service.save_group(ScriptGroup("dev", "开发"), create=True)
        with self.assertRaisesRegex(ValueError, "列表已更新"):
            await service.reorder_script("first", "second", after=True, expected=outdated)
        with (
            patch.object(self.store, "save", side_effect=OSError("write failed")),
            self.assertRaisesRegex(OSError, "write failed"),
        ):
            await service.reorder_script("first", "second", after=True, expected=service.config)
        self.assertEqual(service.config, self.store.load())
        self.assertEqual([item.id for item in service.config.scripts], ["first", "second"])

    async def test_reorder_group_persists_order_without_changing_scripts(self):
        first = ScriptGroup("dev", "开发")
        empty = ScriptGroup("empty", "空分组")
        last = ScriptGroup("ops", "运维")
        scripts = [
            self.script("dev-one", group_id=first.id, pinned=True),
            self.script("outside"),
            self.script("ops-one", group_id=last.id),
            self.script("dev-two", group_id=first.id),
        ]
        self.store.save(scripts, [first, empty, last])
        service = LauncherService(self.store)

        await service.reorder_group(last.id, first.id, after=False, expected=service.config)
        self.assertEqual(LauncherService(self.store).config.groups, [last, first, empty])
        await service.reorder_group(last.id, empty.id, after=True, expected=service.config)
        self.assertEqual(self.store.load().groups, [first, empty, last])
        self.assertEqual(self.store.load().scripts, scripts)

    async def test_reorder_group_rejects_stale_or_missing_groups_and_failed_saves(self):
        first, second = ScriptGroup("dev", "开发"), ScriptGroup("ops", "运维")
        self.store.save([], [first, second])
        service = LauncherService(self.store)
        outdated = service.config
        await service.save_group(ScriptGroup("extra", "其他"), create=True)

        with self.assertRaisesRegex(ValueError, "分组列表已更新"):
            await service.reorder_group(first.id, second.id, after=True, expected=outdated)
        with self.assertRaisesRegex(ValueError, "分组不存在"):
            await service.reorder_group(first.id, "missing", after=True, expected=service.config)
        with (
            patch.object(self.store, "save", side_effect=OSError("write failed")),
            self.assertRaisesRegex(OSError, "write failed"),
        ):
            await service.reorder_group(first.id, second.id, after=True, expected=service.config)
        self.assertEqual(service.config, self.store.load())
        self.assertEqual(service.config.groups[:2], [first, second])

    async def test_moving_running_script_preserves_its_run(self):
        group = ScriptGroup("dev", "开发")
        target = self.root / "wait.py"
        target.write_text("import time\nprint('ready', flush=True)\ntime.sleep(60)\n", encoding="utf8")
        script = Script("wait", "等待", "python", str(target))
        self.store.save([script], [group])
        service = LauncherService(self.store)
        self.addAsyncCleanup(service.shutdown)
        self.assertTrue(await service.start(script.id))
        first_run = service.run(script.id)
        self.assertFalse(await service.start(script.id))
        await service.move_script(script.id, group.id)
        self.assertIs(first_run, service.run(script.id))
        with self.assertRaisesRegex(ValueError, "停止"):
            await service.delete_script(script.id)
        await service.shutdown()
        self.assertEqual(first_run.view().status, "已停止")

    async def test_appearance_survives_script_and_group_changes(self):
        group = ScriptGroup("dev", "开发")
        service = LauncherService(self.store)
        appearance = {"theme": "dark", "accent": "#29684F", "font_size": 17}
        await service.save_appearance(appearance)
        await service.save_group(group, create=True)
        await service.save_script(self.script("one", group_id=group.id), None)
        await service.delete_group(group.id)
        loaded = LauncherService(self.store).config
        self.assertEqual(loaded.appearance, appearance)
        self.assertEqual(loaded.scripts[0].group_id, None)

    async def test_open_tools_survive_settings_changes_and_do_not_reappear_after_removal(self):
        vscode = DirectoryTool("vscode", "VS Code", r"C:\Tools\Code.exe", "--new-window")
        mac = DirectoryTool("zed", "Zed", "/Applications/Zed.app")
        detected = DirectoryTools((vscode,))
        other_platform = "macos" if PLATFORM == "windows" else "windows"
        other_settings = DirectoryTools((mac,), mac.id)
        self.store.save([], directory_tools={other_platform: other_settings})
        with patch("launcher.service.detected_tools", return_value=detected) as scan:
            service = LauncherService(self.store)
            initial = await service.get_directory_tools()
            self.assertEqual(initial.default, FILE_MANAGER)
            self.assertEqual(initial.tools, (vscode,))
            await service.save_directory_tools(DirectoryTools((vscode,), vscode.id), initial)
            await service.save_appearance({"theme": "dark"})
            await service.save_script(self.script("one"), None)

            service = LauncherService(self.store)
            current = await service.get_directory_tools()
            self.assertEqual(current.default, vscode.id)
            await service.save_directory_tools(DirectoryTools(), current)
            reloaded = LauncherService(self.store)
            self.assertEqual(await reloaded.get_directory_tools(), DirectoryTools())
            self.assertEqual(reloaded.config.directory_tools[other_platform], other_settings)
            self.assertEqual(reloaded.config.appearance, {"theme": "dark"})
            self.assertIsNotNone(reloaded.script("one"))
            scan.assert_called_once()

    async def test_cancelled_save_still_commits_in_memory_and_on_disk(self):
        entered, release = Event(), Event()
        store = self.store

        class SlowStore(ScriptStore):
            def save(self, scripts, groups=None, **settings):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("测试未解除写入")
                store.save(scripts, groups, **settings)

        service = LauncherService(SlowStore(store.path))
        script = self.script("saved")
        pending = asyncio.create_task(service.save_script(script, None))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            pending.cancel()
        finally:
            release.set()

        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(service.config, store.load())
        self.assertEqual(service.config.scripts, [script])
