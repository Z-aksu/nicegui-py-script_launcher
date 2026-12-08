import unittest

from launcher.ui.log_view import retention_patch


class LogViewPatchTests(unittest.TestCase):
    def test_repeated_lines_find_overlap_after_many_false_starts(self):
        prefix = "😀\n" + "request status OK " * 12
        line = "health check http://localhost:8080/health status OK " * 3
        previous = prefix + "".join(f"{line} request={index:05d}\n" for index in range(600))
        removed = len(prefix) + previous[len(prefix):].index("\n", 1800) + 1
        appended = f"{line} request=00600\n"
        current = previous[removed:] + appended

        self.assertEqual(retention_patch(previous, current), (removed + 1, appended))

    def test_no_overlap_requires_replacement(self):
        self.assertIsNone(retention_patch("old " * 100, "new " * 100))

    def test_short_overlap_can_use_smaller_anchor(self):
        previous = "cut " * 500 + "shared " * 40
        current = "shared " * 40 + "new\n"

        self.assertEqual(retention_patch(previous, current), (2000, "new\n"))
