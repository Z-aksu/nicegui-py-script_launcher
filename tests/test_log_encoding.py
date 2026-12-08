import codecs
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

if sys.platform != "win32":
    raise unittest.SkipTest("Windows process tests")

from launcher.config import Script, ScriptGroup, ScriptStore
from launcher.logs import LogBuffer, normalize_encoding
from launcher.process import TaskRun, command_line


class LogEncodingTests(unittest.TestCase):
    def test_split_bom_and_multibyte_character_survive_replay(self):
        log = LogBuffer()
        log.append("标题\n")
        output = codecs.BOM_UTF32_LE + "中文".encode("utf-32-le")
        for byte in output:
            log.append(bytes([byte]), "stdout")
        log.append(b"", "stdout")
        self.assertEqual(log.render("auto"), "标题\n中文")
        self.assertEqual(log.render(normalize_encoding("CP12000")), "标题\n中文")
        self.assertEqual(normalize_encoding("65001"), "utf8")
        with self.assertRaises(ValueError):
            normalize_encoding("CP99999")

    def test_partial_lines_remain_visible_without_merging_two_streams(self):
        log = LogBuffer()
        log.append(b"[", "stdout")
        self.assertEqual(log.render("auto"), "[")
        log.append(b"error\n", "stderr")
        self.assertEqual(log.render("auto"), "error\n[")
        log.append(b"]\n", "stdout")
        self.assertEqual(log.render("auto"), "error\n[]\n")

    def test_mixed_live_output_can_be_redecoded_without_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.py"
            path.write_text(
                "import sys, time\n"
                "print('stdout: 中文', flush=True)\n"
                "sys.stderr.buffer.write('stderr: 日志不是乱码\\n'.encode('gbk'))\n"
                "sys.stderr.buffer.flush()\n"
                "time.sleep(60)\n",
                encoding="utf8",
            )
            task = TaskRun(
                Script("mixed", "Mixed output", "python", str(path), python_executable=sys.executable)
            )
            task.start()
            try:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    preview = task.output(("utf8", "gbk"))
                    if "stdout: 中文" in preview and "stderr: 日志不是乱码" in preview:
                        break
                    sleep(0.02)
                self.assertTrue(task.is_running())
                self.assertIn("stdout: 中文", task.output())
                self.assertIn("stderr: 日志不是乱码", task.output(("utf8", "gbk")))
                revision = task.view().log_revision
                task.set_log_encodings(("utf8", "gbk"))
                self.assertGreater(task.view().log_revision, revision)
                self.assertIn("stderr: 日志不是乱码", task.output())
                self.assertTrue(task.is_running())
                revision = task.view().log_revision
            finally:
                task.stop()
                task._thread.join(5)
            view = task.view()
            self.assertEqual((view.status, view.running), ("已停止", False))
            self.assertGreater(view.log_revision, revision)
            stop_message = "[工作台] 脚本已停止。\n"
            output = task.output(("utf8", "gbk"))
            self.assertTrue(output.endswith(stop_message), output)
            self.assertEqual(output.count(stop_message), 1)
            self.assertIn("stderr: 日志不是乱码", output)
            task.stop()
            self.assertEqual(task.view().log_revision, view.log_revision)

    def test_legacy_groups_and_cmd_codepage_survive_log_encoding_changes(self):
        with TemporaryDirectory() as directory:
            store = ScriptStore(Path(directory) / "scripts.json")
            group = ScriptGroup("dev", "开发")
            group_data = {"id": group.id, "name": group.name}
            scripts = [
                {
                    "id": encoding,
                    "name": encoding,
                    "mode": "cmd",
                    "target": "echo ready",
                    "cwd": directory,
                    "encoding": encoding,
                    "group_id": group.id,
                }
                for encoding in ("utf8", "oem")
            ]
            store.path.write_text(
                json.dumps({"version": 2, "scripts": scripts, "groups": [group_data]}), encoding="utf8"
            )
            loaded = store.load()
            utf8, oem = [replace(item, encoding="auto") for item in loaded.scripts]
            self.assertIn("chcp 65001", command_line(utf8)[1])
            self.assertNotIn("chcp 65001", command_line(oem)[1])
            store.save([utf8, oem], loaded.groups)
            self.assertEqual(store.load().scripts, [utf8, oem])
            self.assertEqual(store.load().groups, [group])

    def test_stderr_pipe_drains_before_stdout_writes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "flood.py"
            path.write_text(
                "import sys\n"
                "sys.stderr.buffer.write((b'e' * 7999 + b'\\n') * 80 + b'END STDERR\\n')\n"
                "sys.stderr.buffer.flush()\n"
                "print('END STDOUT')\n",
                encoding="utf8",
            )
            task = TaskRun(Script("flood", "Flood", "python", str(path), python_executable=sys.executable))
            task.start()
            try:
                task._thread.join(8)
                self.assertFalse(task.is_running())
                view = task.view()
                self.assertEqual((view.status, view.running), ("已完成 · 退出码 0", False))
                output = task.output()
                self.assertEqual(len(output), 100_000)
                self.assertIn("END STDOUT", output)
                self.assertIn("END STDERR", output)
                self.assertNotIn("[工作台] 脚本已停止。", output)
            finally:
                task.stop()
                task._thread.join(5)
