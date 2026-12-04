"""主题、强调色与字号设置。"""

import json
from dataclasses import asdict
from functools import partial

from nicegui import ui

from ..appearance import FONT_SIZES, PRESET_ACCENTS, THEMES, Appearance
from ..service import LauncherService


def _accent_colors(accent: str, dark: bool) -> tuple[str, str]:
    """按对比度选强调色文字，必要时调整链接和边框用色。"""

    def channels(color: str) -> tuple[int, ...]:
        return tuple(int(color[index : index + 2], 16) for index in (1, 3, 5))

    def luminance(color: str) -> float:
        return sum(
            weight * (level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4)
            for weight, level in zip(
                (0.2126, 0.7152, 0.0722), (part / 255 for part in channels(color)), strict=True
            )
        )

    def contrast(a: str, b: str) -> float:
        low, high = sorted((luminance(a), luminance(b)))
        return (high + 0.05) / (low + 0.05)

    ink = max(("#000000", "#FFFFFF"), key=lambda color: contrast(accent, color))
    surface, target = ("#151F2D", "#FFFFFF") if dark else ("#F8FAFC", "#000000")
    base = channels(accent)
    final = channels(target)
    for factor in range(11):
        readable = "#" + "".join(
            f"{round(a + (b - a) * factor / 10):02X}" for a, b in zip(base, final, strict=True)
        )
        if contrast(readable, surface) >= 4.5:
            return ink, readable
    return ink, target


def _stylesheet(settings: Appearance) -> str:
    ink, readable = _accent_colors(settings.accent, settings.theme == "dark")
    return (
        f"html {{ font-size: {settings.font_size}px; }} "
        f"body {{ --accent-fill: {settings.accent}; --accent-ink: {ink}; "
        f"--accent: {readable}; --q-primary: {readable}; }}"
    )


class AppearanceControl:
    def __init__(self, service: LauncherService):
        self.service = service
        self.current = Appearance.from_config(service.config.appearance)
        self.dark_mode = ui.dark_mode(self.current.theme == "dark")
        ui.add_head_html(f'<style id="launcher-appearance">{_stylesheet(self.current)}</style>')

    def apply(self, appearance: Appearance) -> None:
        self.current = appearance
        self.dark_mode.set_value(appearance.theme == "dark")
        ui.run_javascript(
            f'document.getElementById("launcher-appearance").textContent = {json.dumps(_stylesheet(appearance))}'
        )

    async def edit(self) -> None:
        def set_color(color: str) -> None:
            accent.set_value(color)

        def set_defaults() -> None:
            defaults = Appearance()
            theme.set_value(defaults.theme)
            font_size.set_value(defaults.font_size)
            accent.set_value(defaults.accent)

        async def save() -> None:
            if not apply.enabled:
                return
            try:
                appearance = Appearance(theme.value, accent.value or "", font_size.value)
            except ValueError as exc:
                error.set_text(str(exc))
                return
            apply.disable()
            cancel.disable()
            dialog.props("persistent")
            try:
                await self.service.save_appearance(asdict(appearance))
                self.apply(appearance)
                dialog.submit(True)
            except (OSError, ValueError) as exc:
                error.set_text(str(exc))
            finally:
                if not apply.is_deleted:
                    apply.enable()
                    cancel.enable()
                    dialog.props(remove="persistent")

        with ui.dialog() as dialog, ui.card().classes("dialog-card"):
            ui.label("外观设置").classes("dialog-title")
            theme = (
                ui.select(THEMES, value=self.current.theme, label="主题")
                .props("outlined dense stack-label")
                .classes("full-width")
            )
            font_size = ui.select(FONT_SIZES, value=self.current.font_size, label="界面字号").props(
                "outlined dense stack-label"
            )
            font_size.classes("full-width")
            accent = (
                ui.color_input(
                    "强调色",
                    value=self.current.accent,
                    placeholder="#29684F",
                    preview=True,
                )
                .props("outlined dense stack-label maxlength=7")
                .classes("full-width")
            )
            accent.button.props('dense aria-label="选择强调色"').tooltip("选择强调色")
            with ui.row().classes("accent-presets"):
                for color, label in PRESET_ACCENTS.items():
                    ui.button(label, on_click=partial(set_color, color)).props("outline no-caps dense").style(
                        f"--swatch: {color}"
                    ).classes("accent-preset")
            error = ui.label().classes("form-error").props("role=alert")
            with ui.row().classes("dialog-actions"):
                ui.button("恢复默认", on_click=set_defaults).props("flat no-caps").classes("appearance-reset")
                cancel = ui.button("取消", on_click=dialog.close).props("flat no-caps")
                apply = (
                    ui.button("保存", on_click=save, color=None)
                    .props("unelevated no-caps")
                    .classes("accent-button")
                )
        try:
            await dialog
        finally:
            dialog.delete()
