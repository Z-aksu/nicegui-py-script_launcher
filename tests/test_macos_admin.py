import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from launcher import macos_admin, process_posix
from launcher.config import Script, ScriptStore


class AdminConfigurationTests(unittest.TestCase):
    def test_opt_in_round_trips_and_old_scripts_remain_unprivileged(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ScriptStore(Path(directory) / "scripts.json")
            ordinary = Script("plain", "Plain Shell", "shell", "echo plain")
            admin = Script("admin", "Admin Shell", "shell", "id -u", macos_admin=True)
            store.save([ordinary, admin])
            self.assertNotIn("macos_admin", ordinary.saved_fields())
            self.assertEqual(store.load().scripts, [ordinary, admin])

    def test_only_plain_sudo_commands_get_the_migration_button(self):
        self.assertEqual(macos_admin.legacy_sudo_command("sudo longnows r local"), "longnows r local")
        self.assertEqual(macos_admin.legacy_sudo_command("/usr/bin/sudo /usr/bin/id -u"), "/usr/bin/id -u")
        for command in ("sudo -u nobody id", "sudo id > file", "sudo echo $HOME", "sudo id && echo done"):
            with self.subTest(command=command):
                self.assertIsNone(macos_admin.legacy_sudo_command(command))

    def test_admin_mode_rejects_non_shell_and_double_sudo(self):
        with self.assertRaisesRegex(ValueError, "仅支持 Shell"):
            Script("cmd", "CMD", "cmd", "echo hello", macos_admin=True)
        with self.assertRaisesRegex(ValueError, "移除命令开头的 sudo"):
            macos_admin.validate_admin_command("sudo id")


@unittest.skipUnless(os.name == "posix" and shutil.which("cc"), "POSIX and a C compiler are needed")
class AdminProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.runner = Path(temp.name) / "runner"
        source = Path(__file__).resolve().parents[1] / "launcher" / "macos_helpers" / "run_admin.c"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(cls.runner)], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.fake_sudo = self.directory / "sudo"
        helper = self.directory / "sudo.py"
        helper.write_text(
            """
import os
import socket
import sys
import time

assert sys.argv[1:5] == ["-A", "-u", "root", "--"]
action = os.environ["TEST_AUTH_ACTION"]
assert os.environ["WORKBENCH_AUTH_COMMAND"]
assert os.environ["SUDO_ASKPASS"] == "/unused/workbench-askpass"
if action != "cached":
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
        address = os.environ["WORKBENCH_AUTH_STATUS"]
        sender.sendto(b"W", address)
        if action == "waiting":
            time.sleep(60)
        elif action == "cancel":
            sender.sendto(b"C", address)
            sys.exit(1)
        elif action == "deny":
            sys.exit(1)
        else:
            sender.sendto(b"V", address)
os.execv(sys.argv[5], sys.argv[5:])
""",
            encoding="utf-8",
        )
        self.fake_sudo.write_text(
            f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(helper))} "$@"\n',
            encoding="utf-8",
        )
        self.fake_sudo.chmod(0o700)

    def start_task(self, action, command):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"TEST_AUTH_ACTION": action}))
        stack.enter_context(patch.object(macos_admin, "SUDO", str(self.fake_sudo)))
        stack.enter_context(patch.object(macos_admin, "_helpers", return_value=(
            Path("/unused/workbench-askpass"), self.runner,
        )))
        # Exercise the actual POSIX run loop and C runner with the shell WSL provides.
        stack.enter_context(patch.object(process_posix, "command_line", return_value=(
            ["/bin/sh", "-c", command], self.directory,
        )))
        task = process_posix.TaskRun(Script("admin", "Admin", "shell", command, macos_admin=True))
        self.addCleanup(self.stop_task, task)
        task.start()
        return task

    def stop_task(self, task):
        task.stop()
        self.assert_finishes(task)

    def assert_finishes(self, task):
        task._thread.join(5)
        self.assertFalse(task._thread.is_alive(), task.output())

    def wait_for(self, task, condition):
        deadline = time.monotonic() + 5
        while task.is_running() and time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.02)
        self.assertTrue(condition(), f"{task.view().status}\n{task.output()}")

    def test_prompt_success_and_cache_hit_continue_same_run_with_separate_logs(self):
        for action in ("success", "cached"):
            with self.subTest(action=action):
                task = self.start_task(action, "read line || printf 'no stdin\\n'; printf 'stderr\\n' >&2; exit 7")
                self.assert_finishes(task)
                self.assertEqual(task.view().status, "运行失败 · 退出码 7")
                self.assertIn("\nno stdin\n", task.output())
                self.assertIn("\nstderr\n", task.output())

    def test_cancel_or_deny_before_command_starts(self):
        for action, status in (("cancel", "授权已取消"), ("deny", "授权失败 · 退出码 1")):
            with self.subTest(action=action):
                task = self.start_task(action, "touch started")
                self.assert_finishes(task)
                self.assertEqual(task.view().status, status)
                self.assertFalse((self.directory / "started").exists())

    def test_stop_while_waiting_for_password(self):
        task = self.start_task("waiting", "touch started")
        self.wait_for(task, lambda: task.view().status == macos_admin.WAITING)
        self.stop_task(task)
        self.assertEqual(task.view().status, "已停止")
        self.assertFalse((self.directory / "started").exists())

    def test_stop_after_command_starts_ends_its_children(self):
        task = self.start_task("cached", "( sleep 1; touch escaped ) & printf 'ready\\n'; wait")
        self.wait_for(task, lambda: "\nready\n" in task.output())
        self.stop_task(task)
        time.sleep(1.1)
        self.assertEqual(task.view().status, "已停止")
        self.assertFalse((self.directory / "escaped").exists())


if __name__ == "__main__":
    unittest.main()
