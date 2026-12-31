"""Small, per-user desktop preferences. No WebView profile is required."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from core.atomic_files import replace_bytes
from core.mouse_controller import MouseButton

_LOG = logging.getLogger(__name__)
PREVIEW_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class Preferences:
    topmost: bool = True
    draw_button: MouseButton = MouseButton.RIGHT
    preview_color: str = "#E05252"

    @classmethod
    def load(cls, path: Path | None) -> Preferences:
        if path is None:
            return cls()
        try:
            with path.open("rb") as handle:
                raw = handle.read(4097)
            if len(raw) > 4096:
                raise ValueError("oversized settings file")
            values = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(values, dict):
                raise ValueError("settings must be a JSON object")
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, RecursionError):
            _LOG.warning("Ignoring unreadable preferences", exc_info=True)
            return cls()

        topmost = values.get("topmost")
        button = values.get("drawButton")
        color = values.get("previewColor")
        return cls(
            topmost=topmost if isinstance(topmost, bool) else cls.topmost,
            draw_button=MouseButton(button) if button in ("left", "right") else cls.draw_button,
            preview_color=color.upper() if isinstance(color, str) and PREVIEW_COLOR_RE.fullmatch(color)
            else cls.preview_color,
        )

    def save(self, path: Path) -> None:
        values = {
            "topmost": self.topmost,
            "drawButton": self.draw_button.value,
            "previewColor": self.preview_color,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_bytes(path, json.dumps(values, indent=2).encode("utf-8"))
