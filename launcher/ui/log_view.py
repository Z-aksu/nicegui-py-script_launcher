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

    # 旧日志末尾会出现在新日志中，用它寻找从长到短的重叠。
    # 避免从新日志开头找锚点时，先命中一长串将被裁掉的重复内容。
    end = min(len(previous) - 1, len(current))
    for anchor_size in (1024, 128):
        anchor = previous[-anchor_size:]
        if end < anchor_size:
            continue
        for _ in range(8):
            match = current.rfind(anchor, 0, end)
            if match < 0:
                break
            overlap = match + anchor_size
            prefix = len(previous) - overlap
            if previous.endswith(current[:overlap]):
                removed = len(previous[:prefix].encode("utf-16-le")) // 2
                return removed, current[overlap:]
            end = overlap - 1
        end = min(end, anchor_size - 1)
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
