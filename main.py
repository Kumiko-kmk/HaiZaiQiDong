"""Entry point for the Windows sketch drawer."""

import ctypes
import logging
import sys

from core.elevation import ElevationError, ensure_administrator, show_elevation_error


def _launch() -> None:
    from core.runtime_logging import configure_runtime_logging
    from gui.pythonnet_runtime import configure_frozen_pythonnet
    from gui.tk_env import ensure_tcl_tk_env

    configure_runtime_logging()
    configure_frozen_pythonnet()
    ensure_tcl_tk_env()

    from gui.webview_app import run_app

    run_app()


def main() -> int:
    # Drawing in a normal window, editing and importing need no elevation.
    # Users with an elevated target can still opt in to the Windows UAC prompt.
    if "--admin" in sys.argv[1:]:
        try:
            if not ensure_administrator():
                return 0
        except ElevationError as exc:
            show_elevation_error(str(exc))
            return 1

    try:
        _launch()
    except Exception as exc:
        logging.getLogger(__name__).exception("Desktop startup failed")
        message = (
            "启动失败。请检查程序文件是否完整、用户数据目录是否可写，"
            "并确认已安装 Microsoft Edge WebView2 运行库。\n\n"
            f"{exc}\n\n"
            r"如有运行日志，请查看 %APPDATA%\HaiZaiQiDong\logs\runtime.log。"
        )
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(None, message, "还在启动", 0x10)
        else:
            print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
