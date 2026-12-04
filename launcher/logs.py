"""子进程日志编码识别与有界原始输出回放。"""

import codecs
import re
import sys
from collections import deque
from dataclasses import dataclass

ENCODING_LABELS = {
    "auto": "自动（优先 UTF-8）",
    "utf8": "UTF-8",
    "gbk": "GBK",
    "ansi": "系统 ANSI",
    "oem": "系统 OEM",
}
WINDOWS = sys.platform == "win32"
_CODECS = {"utf8": "utf-8", "gbk": "gbk", "ansi": "mbcs", "oem": "oem"}
if not WINDOWS:
    # 其他平台没有 Windows 的系统代码页。旧配置继续可读，运行时使用 UTF-8。
    _CODECS.update(ansi="utf-8", oem="utf-8")
_AUTO_CODECS = ("utf-8", "mbcs", "oem") if WINDOWS else ("utf-8", "gbk")
_UNICODE_CODE_PAGES = {
    "cp65001": "utf-8",
    "cp1200": "utf-16-le",
    "cp1201": "utf-16-be",
    "cp12000": "utf-32-le",
    "cp12001": "utf-32-be",
}
_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_OUTPUT_LIMIT = 100_000
_HISTORY_LIMIT = 512 * 1024
_ENTRY_LIMIT = 4096


def _codec_name(encoding):
    return _CODECS.get(encoding) or _UNICODE_CODE_PAGES.get(encoding, encoding)


def normalize_encoding(value):
    """将界面选项或 Windows 代码页转换为配置值。"""
    value = value.strip().casefold()
    for encoding, label in ENCODING_LABELS.items():
        if value in (encoding, label.casefold()):
            return encoding
    if match := re.fullmatch(r"(?:cp)?([0-9]{1,5})", value):
        encoding = f"cp{int(match[1])}"
        try:
            codecs.getincrementaldecoder(_codec_name(encoding))
        except LookupError:
            pass
        else:
            return "utf8" if encoding == "cp65001" else encoding
    raise ValueError("请选择日志编码，或输入有效的 Windows 代码页，例如 CP932。")


class _StreamEncoding:
    def __init__(self):
        self.prefix = b""
        self.candidates = {name: codecs.getincrementaldecoder(name)() for name in _AUTO_CODECS}

    def feed(self, data):
        if len(self.prefix) < 4:
            self.prefix = (self.prefix + data[:4])[:4]
        if self.bom() is not None:
            self.candidates.clear()
        for name, decoder in tuple(self.candidates.items()):
            try:
                decoder.decode(data, final=not data)
            except UnicodeError:
                del self.candidates[name]

    def bom(self):
        return next(((marker, codec) for marker, codec in _BOMS if self.prefix.startswith(marker)), None)

    def snapshot(self, offset):
        return StreamSnapshot(self.bom(), next(iter(self.candidates), "utf-8"), offset)


@dataclass(frozen=True)
class StreamSnapshot:
    bom: tuple[bytes, str] | None
    fallback: str
    offset: int

    def replay(self, encoding):
        offset = self.offset
        codec = None if encoding == "auto" else _codec_name(encoding)
        marker = b""
        bom = self.bom
        if bom is not None and codec in (None, bom[1]):
            marker, codec = bom
        if codec is None:
            codec = self.fallback
        unit = 4 if codec.startswith("utf-32") else 2 if codec.startswith("utf-16") else 1
        return _ReplayDecoder(codec, len(marker) if offset == 0 else (-offset) % unit, offset > 0)


class _ReplayDecoder:
    def __init__(self, codec, skip, trimmed):
        self.decoder = codecs.getincrementaldecoder(codec)(errors="replace")
        self.skip = skip
        self.align_utf8 = trimmed and codec == "utf-8"

    def decode(self, data):
        if not data:
            return self.decoder.decode(b"", final=True)
        if self.skip:
            skipped = min(len(data), self.skip)
            data = data[skipped:]
            self.skip -= skipped
        if data and self.align_utf8:
            start = 0
            while start < len(data) and data[start] & 0xC0 == 0x80:
                start += 1
            data = data[start:]
            self.align_utf8 = not data
        return self.decoder.decode(data)


class LogBuffer:
    """按接收顺序保留两路日志。调用方负责串行访问。"""

    def __init__(self):
        self._entries = deque()
        self._size = 0
        self._streams = {name: _StreamEncoding() for name in ("stdout", "stderr")}
        self._offsets = dict.fromkeys(self._streams, 0)
        self.has_process_output = False

    def append(self, data, stream=None):
        # 子进程的空字节代表 EOF。启动器的消息已经是文本。
        if stream is not None:
            self._streams[stream].feed(data)
            self.has_process_output |= bool(data)
        self._entries.append((stream, data))
        self._size += len(data)
        while self._size > _HISTORY_LIMIT or len(self._entries) > _ENTRY_LIMIT:
            source, removed = self._entries.popleft()
            self._size -= len(removed)
            if source is not None:
                self._offsets[source] += len(removed)

    def snapshot(self):
        return LogSnapshot(
            tuple(self._entries),
            self._streams["stdout"].snapshot(self._offsets["stdout"]),
            self._streams["stderr"].snapshot(self._offsets["stderr"]),
        )

    def render(self, encoding, stderr_encoding=""):
        return self.snapshot().render(encoding, stderr_encoding)


@dataclass(frozen=True)
class LogSnapshot:
    """回放只读快照，读取管道的线程无需等待解码。"""

    entries: tuple[tuple[str | None, bytes | str], ...]
    stdout: StreamSnapshot
    stderr: StreamSnapshot

    def render(self, encoding: str, stderr_encoding: str = "") -> str:
        decoders = {
            name: getattr(self, name).replay(choice)
            for name, choice in (("stdout", encoding), ("stderr", stderr_encoding or encoding))
        }
        parts = []
        pending = {}
        last_stream = None

        def emit(text, stream):
            nonlocal last_stream
            if parts and last_stream != stream and not parts[-1].endswith(("\r", "\n")):
                if not text.startswith(("\r", "\n")):
                    parts.append("\n")
            parts.append(text)
            last_stream = stream

        def emit_pending(stream):
            if stream in pending:
                emit("".join(pending.pop(stream)), stream)

        for stream, data in self.entries:
            if stream is None:
                for name in tuple(pending):
                    emit_pending(name)
                emit(data, stream)
                continue
            # 管道可能把一行拆成多次读取。拼好一行再合并，避免另一路插到行中间。
            line, newline, tail = decoders[stream].decode(data).rpartition("\n")
            if newline:
                emit_pending(stream)
                emit(line + newline, stream)
            if tail:
                pending.setdefault(stream, []).append(tail)
            if not data:
                emit_pending(stream)
        # 未换行的内容也要实时可见。下一次收到数据时继续从原始字节拼接。
        for stream in tuple(pending):
            emit_pending(stream)
        return "".join(parts)[-_OUTPUT_LIMIT:]
