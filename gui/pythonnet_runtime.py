"""Configure pythonnet for a frozen Windows application."""

from __future__ import annotations

import sys
from pathlib import Path

RUNTIME_CONFIG_NAME = "pythonnet.runtime.config"


def configure_frozen_pythonnet() -> None:
    """Use the application runtime config without changing file download markers."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return

    bundle_root = Path(sys._MEIPASS)

    config_path = bundle_root / RUNTIME_CONFIG_NAME
    if not config_path.is_file():
        raise RuntimeError(f"Missing bundled pythonnet config: {config_path}")

    from pythonnet import set_runtime

    set_runtime(
        "netfx",
        domain="HaiZaiQiDong",
        config_file=str(config_path),
    )
