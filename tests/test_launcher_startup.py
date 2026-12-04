import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows process tests")

import _winapi

from launcher import process_windows as launcher_process
from launcher.config import Script, ScriptStore
from launcher.process import TaskRun, command_line


class WorkingDirectoryTests(unittest.TestCase):
    def test_cmd_rejects_unc_and_device_paths_without_accessing_them(self):
        paths = (
            r"\\server\share\project",
            r"\\?\UNC\server\share\project",
            r"\\?\C:\project",
            r"\\.\C:\project",
        )
        with patch.object(type(Path()), "is_dir", side_effect=AssertionError("unexpected filesystem access")):
            for directory in paths:
                with self.subTest(directory=directory), self.assertRaisesRegex(ValueError, "盘符路径"):
                    command_line(Script("cmd", "CMD", "cmd", "echo ready", cwd=directory))

    def test_legacy_config_with_unc_loads_but_does_not_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            store = ScriptStore(Path(temp) / "scripts.json")
            original = Script(
                "cmd", "CMD", "cmd", "echo ready", cwd=r"\\server\share\project", encoding="utf8"
            )
            store.save([original])
            [loaded] = store.load().scripts
            self.assertEqual(loaded, original)

            task = TaskRun(loaded)
            with patch.object(launcher_process, "spawn_suspended") as spawn:
                task.start()
                task._thread.join(5)
                self.assertFalse(task._thread.is_alive())
                spawn.assert_not_called()
            view = task.view()
            self.assertEqual((view.status, view.running), ("启动失败", False))
            self.assertIn("盘符路径", task.output())

    def test_node_can_validate_unc_working_directory(self):
        script = Script("node", "Node", "node", r"C:\script.js", cwd=r"\\server\share\project")
        with patch.object(type(Path()), "is_dir", return_value=True):
            self.assertEqual(script.validate_directory(), Path(script.cwd))


class StartupCancellationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.marker = Path(directory.name) / "started.txt"
        self.task = TaskRun(Script("cmd", "CMD", "cmd", "echo started > started.txt", directory.name))
        self.entered = threading.Event()
        self.release = threading.Event()

    def wait_for_stop_while_blocked(self):
        self.assertTrue(self.entered.wait(5), "The start did not reach the expected stage")
        stopped = threading.Event()
        states = []

        def check_status_and_stop():
            view = self.task.view()
            states.append((view.status, view.running))
            self.task.stop()
            view = self.task.view()
            states.append((view.status, view.running))
            stopped.set()

        observer = threading.Thread(target=check_status_and_stop, daemon=True)
        observer.start()
        try:
            self.assertTrue(stopped.wait(1), "The status read or stop was blocked by startup")
            self.assertEqual(states, [("启动中", True), ("停止中", True)])
        finally:
            self.release.set()
            observer.join(5)

    def finish_task(self):
        self.release.set()
        self.task._thread.join(5)
        self.assertFalse(self.task._thread.is_alive())
        self.assertFalse(self.marker.exists(), "The cancelled command executed")

    def test_stop_during_path_resolution_skips_creation(self):
        original = launcher_process.command_line

        def slow_command_line(script):
            self.entered.set()
            self.release.wait(5)
            return original(script)

        with (
            patch.object(launcher_process, "command_line", side_effect=slow_command_line),
            patch.object(launcher_process, "spawn_suspended") as spawn,
        ):
            self.task.start()
            try:
                self.wait_for_stop_while_blocked()
            finally:
                self.finish_task()
            spawn.assert_not_called()
        view = self.task.view()
        self.assertEqual((view.status, view.running), ("已停止", False))

    def test_stop_during_process_creation_terminates_suspended_child(self):
        original = launcher_process.spawn_suspended
        processes = []

        def slow_spawn(*args):
            result = original(*args)
            current = _winapi.GetCurrentProcess()
            duplicate = _winapi.DuplicateHandle(
                current, result[0], current, 0, False, _winapi.DUPLICATE_SAME_ACCESS
            )
            processes.append(duplicate)
            self.entered.set()
            self.release.wait(5)
            return result

        try:
            with patch.object(launcher_process, "spawn_suspended", side_effect=slow_spawn):
                self.task.start()
                try:
                    self.wait_for_stop_while_blocked()
                finally:
                    self.finish_task()
            view = self.task.view()
            self.assertEqual((view.status, view.running), ("已停止", False))
            self.assertEqual(len(processes), 1)
            self.assertEqual(_winapi.WaitForSingleObject(processes[0], 5000), _winapi.WAIT_OBJECT_0)
        finally:
            for process in processes:
                _winapi.CloseHandle(process)


if __name__ == "__main__":
    unittest.main()
