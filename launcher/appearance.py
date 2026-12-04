"""和脚本配置一起保留本机外观偏好。"""

import logging
import re
from dataclasses import dataclass

PRESET_ACCENTS = {
    "#285E9C": "深海蓝",
    "#29684F": "松绿色",
    "#6B5194": "岩紫色",
    "#945128": "暖铜色",
}
FONT_SIZES = {14: "紧凑", 15: "标准", 17: "较大"}
THEMES = {"light": "浅色", "dark": "深色"}
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Appearance:
    theme: str = "light"
    accent: str = "#285E9C"
    font_size: int = 15

    def __post_init__(self):
        if (
            not isinstance(self.theme, str)
            or self.theme not in THEMES
            or type(self.font_size) is not int
            or self.font_size not in FONT_SIZES
        ):
            raise ValueError("请选择可用的主题和字号。")
        accent = self.accent.strip().upper() if isinstance(self.accent, str) else ""
        if not re.fullmatch(r"#[0-9A-F]{6}", accent):
            raise ValueError("请输入六位十六进制颜色，例如 #29684F。")
        object.__setattr__(self, "accent", accent)

    @classmethod
    def from_config(cls, data: dict | None):
        if data is not None:
            try:
                return cls(**data)
            except (TypeError, ValueError):
                log.warning("外观设置无效，使用默认外观")
        return cls()
