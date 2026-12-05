"""应用日志更新，并把纯文本交给浏览器显示。"""

import re

from nicegui.element import Element

_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])")


def clean_output(text: str) -> str:
    return _ANSI_ESCAPE.sub("", text).replace("\r\n", "\n").replace("\r", "\n").replace("\0", "")


def retention_patch(previous: str, current: str) -> tuple[int, str] | None:
    """返回应从开头裁掉的 UTF-16 单元数和应追加的文本。"""
    if current.startswith(previous):
        return 0, current[len(previous) :]

    # 当前日志达到上限后，旧前缀会被裁掉。用短锚点定位，再验证整段重叠。
    anchor = current[:128]
    if len(anchor) < 128:
        return None
    start = 0
    for _ in range(8):
        start = previous.find(anchor, start + 1)
        if start < 0:
            break
        overlap = previous[start:]
        if current.startswith(overlap):
            removed = len(previous[:start].encode("utf-16-le")) // 2
            return removed, current[len(overlap) :]
    return None


class LogView(Element, component="log_view.js"):
    def __init__(self) -> None:
        super().__init__()
        self.text = ""
        self._stop_notice = ""
        self.classes("log-view")

    def show(self, text: str, *, reset: bool = False, stop_notice: str = "") -> None:
        text = clean_output(text)
        full_text = text + stop_notice
        if full_text == self.text and stop_notice == self._stop_notice and not reset:
            return
        patch = None if reset or self._stop_notice else retention_patch(self.text, text)
        if patch is None:
            self.run_method("replaceText", text, reset, stop_notice)
        else:
            self.run_method("appendText", *patch, stop_notice)
        self.text = full_text
        self._stop_notice = stop_notice
