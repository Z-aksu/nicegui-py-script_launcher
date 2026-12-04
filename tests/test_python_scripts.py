import json
import os
import sys
import time
import unittest
import venv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows launcher tests")

import _winapi
import subprocess

from launcher.config import Script, ScriptGroup, ScriptStore
from launcher.process import TaskRun, command_line


class PythonScriptTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="wx-python-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "中文 项目"
        scripts = self.project / "tools"
        scripts.mkdir(parents=True)
        self.target = scripts / "同步 脚本.py"
        self.target.write_text("print('ready')\n", encoding="utf8")
        self.python = Path(sys.executable)

    def script(self, **changes):
        fields = {"id": "py", "name": "Python", "mode": "python", "target": str(self.target)}
        fields.update(changes)
        return Script(**fields)

    def run_task(self, script):
        task = TaskRun(script)
        task.start()
        self.addCleanup(self.stop_task, task)
        return task

    def stop_task(self, task):
        task.stop()
        task._thread.join(5)
        self.assertFalse(task._thread.is_alive())

    def wait_for_exit(self, task):
        task._thread.join(8)
        self.assertFalse(task._thread.is_alive(), task.output())
        return task.view().status, task.output()

    def test_config_and_file_types(self):
        group = ScriptGroup("dev", "开发")
        defaults = self.script()
        configured = self.script(id="configured", python_executable=str(self.python), group_id=group.id)
        cmd = Script("cmd", "CMD", "cmd", "echo ready")
        node = Script("node", "Node", "node", str(self.target.with_suffix(".mjs")))
        store = ScriptStore(self.root / "settings.json")
        store.save([defaults, configured, cmd, node], [group])
        raw = json.loads(store.path.read_text(encoding="utf8"))
        self.assertNotIn("python_executable", raw["scripts"][0])
        self.assertNotIn("python_executable", raw["scripts"][2])
        self.assertNotIn("python_executable", raw["scripts"][3])
        self.assertEqual(store.load().scripts, [defaults, configured, cmd, node])
        self.assertEqual(defaults.directory(), self.target.parent)
        self.assertIn("python -u", defaults.command_preview())
        self.assertIn(f'"{self.python}"', configured.command_preview())
        self.assertEqual(self.script(target=str(self.target.with_suffix(".PYW"))).mode, "python")

        for values in (
            {"target": "relative.py"},
            {"target": str(self.target.with_suffix(".js"))},
            {"python_executable": "relative.exe"},
            {"python_executable": str(self.root / "runner.cmd")},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.script(**values)

    def test_precedence_of_interpreter_candidates(self):
        project_python = self.project / ".venv" / "Scripts" / "python.exe"
        project_python.parent.mkdir(parents=True)
        project_python.touch()
        cwd_python = self.root / "venv" / "Scripts" / "python.exe"
        cwd_python.parent.mkdir(parents=True)
        cwd_python.touch()

        self.assertEqual(Path(command_line(self.script())[0]), project_python)
        self.assertEqual(Path(command_line(self.script(cwd=str(self.root)))[0]), cwd_python)
        self.assertEqual(Path(command_line(self.script(python_executable=str(self.python)))[0]), self.python)

    def test_path_and_py_launcher_fallback(self):
        alias = self.root / "WindowsApps"
        alias.mkdir()
        (alias / "python.exe").touch()
        launcher_dir = self.root / "launcher"
        launcher_dir.mkdir()
        py = launcher_dir / "py.exe"
        py.touch()
        with patch(
            "launcher.process_windows.path_directories", return_value=(alias, self.python.parent, launcher_dir)
        ):
            self.assertEqual(Path(command_line(self.script())[0]), self.python)
        with patch("launcher.process_windows.path_directories", return_value=(alias, launcher_dir)):
            executable, command, cwd = command_line(self.script())
            self.assertEqual(Path(executable), py)
            self.assertEqual(command, subprocess.list2cmdline([str(py), "-3", "-u", str(self.target)]))
            self.assertEqual(cwd, self.target.parent)
        with patch("launcher.process_windows.path_directories", return_value=(alias,)):
            self.assertEqual(Path(command_line(self.script())[0]), alias / "python.exe")
        with patch("launcher.process_windows.path_directories", return_value=()):
            with self.assertRaisesRegex(FileNotFoundError, "找不到 Python"):
                command_line(self.script())

    def test_missing_executable_and_script_fail_with_context(self):
        with self.assertRaisesRegex(FileNotFoundError, "找不到 Python 解释器"):
            command_line(self.script(python_executable=str(self.root / "missing.exe")))
        with self.assertRaisesRegex(FileNotFoundError, "找不到脚本文件"):
            command_line(self.script(target=str(self.target.with_name("deleted.py"))))

    def test_real_project_venv_args_utf8_and_failure_exit(self):
        environment = self.project / ".venv"
        venv.EnvBuilder(with_pip=False).create(environment)
        dependency = environment / "Lib" / "site-packages" / "launcher_fixture_dependency.py"
        dependency.write_text("NAME = '来自虚拟环境'\n", encoding="utf8")
        self.target.write_text(
            "import json, os, sys\n"
            "from launcher_fixture_dependency import NAME\n"
            "print(json.dumps([sys.argv[1:], os.getcwd(), sys.prefix, NAME], ensure_ascii=False))\n"
            "print('中文错误输出', file=sys.stderr)\n"
            "sys.exit(7)\n",
            encoding="utf8",
        )

        script = self.script(arguments='--name "中文 空格 &" ""')
        with patch.dict(os.environ, {"PYTHONIOENCODING": "cp1252"}):
            state, output = self.wait_for_exit(self.run_task(script))
        self.assertEqual(state, "运行失败 · 退出码 7")
        self.assertIn("中文错误输出", output)
        self.assertIn(str(environment / "Scripts" / "python.exe"), output)
        data = next(json.loads(line) for line in output.splitlines() if line.startswith("["))
        self.assertEqual(data[0], ["--name", "中文 空格 &", ""])
        self.assertEqual(Path(data[1]), self.target.parent)
        self.assertEqual(Path(data[2]), environment)
        self.assertEqual(data[3], "来自虚拟环境")

    def test_live_output_and_stop_terminates_python_child(self):
        self.target.write_text(
            "import os, subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print(os.getcwd())\n"
            "print(f'CHILD {child.pid}')\n"
            "time.sleep(60)\n",
            encoding="utf8",
        )
        task = self.run_task(self.script(cwd=str(self.root), python_executable=str(self.python)))
        until = time.monotonic() + 7
        while time.monotonic() < until:
            lines = task.output().splitlines()
            pids = [int(line.split()[1]) for line in lines if line.startswith("CHILD ")]
            if pids:
                break
            time.sleep(0.025)
        else:
            self.fail(task.output())

        self.assertTrue(task.is_running())
        self.assertIn(str(self.root), lines)
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pids[0])
        try:
            self.stop_task(task)
            view = task.view()
            self.assertEqual((view.status, view.running), ("已停止", False))
            self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), _winapi.WAIT_OBJECT_0)
        finally:
            _winapi.CloseHandle(handle)


if __name__ == "__main__":
    unittest.main()
