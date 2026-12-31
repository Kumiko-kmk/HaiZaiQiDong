"""Resolve bundle and user-writable paths for dev and frozen (PyInstaller) runs."""

from __future__ import annotations

import filecmp
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from core.atomic_files import replace_bytes

_LOG = logging.getLogger(__name__)


APP_NAME = "HaiZaiQiDong"
LEGACY_APP_NAME = "MouseSketchDrawer"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_root() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", project_root()))
    return project_root()


def user_data_root() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        root = Path(appdata) / APP_NAME
        legacy_root = Path(appdata) / LEGACY_APP_NAME
    else:
        root = Path.home() / f".{APP_NAME}"
        legacy_root = Path.home() / f".{LEGACY_APP_NAME}"
    if not root.exists() and legacy_root.is_dir():
        try:
            shutil.copytree(legacy_root, root)
        except OSError:
            pass
    root.mkdir(parents=True, exist_ok=True)
    return root


def bundled_presets_dir() -> Path:
    return bundle_root() / "presets" / "data"


def presets_data_dir() -> Path:
    """Writable built-in preset mirror, kept in sync with the frozen bundle."""
    if not is_frozen():
        dev_dir = project_root() / "presets" / "data"
        dev_dir.mkdir(parents=True, exist_ok=True)
        return dev_dir

    root = user_data_root()
    user_dir = root / "presets" / "data"
    if user_dir.resolve() != root.resolve() / "presets" / "data":
        _LOG.warning("Preset mirror is redirected, reading bundled originals instead")
        return bundled_presets_dir()
    try:
        user_dir.mkdir(parents=True, exist_ok=True)
        _sync_bundled_presets(user_dir)
    except OSError:
        _LOG.warning("Unable to synchronize presets, reading bundled originals instead", exc_info=True)
        return bundled_presets_dir()
    return user_dir


def custom_presets_dir() -> Path:
    """User-created/imported presets, kept separate from bundled source data."""
    directory = user_data_root() / "presets" / "custom"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def history_log_path() -> Path:
    """Persistent draw history shared by development and packaged runs."""
    return user_data_root() / "logs" / "drawing-history.jsonl"


def runtime_log_path() -> Path:
    """Small rotating log used to diagnose input and drawing state transitions."""
    return user_data_root() / "logs" / "runtime.log"


def _backup_builtin(path: Path) -> None:
    """A legacy user preset may also have an sts2_ name. Preserve it on upgrade."""
    folder = path.parent.parent / "backups"
    if folder.resolve() != folder.parent.resolve() / folder.name:
        raise OSError("预设备份文件夹指向其他位置。")
    folder.mkdir(exist_ok=True)
    prefix = path.stem[:64] + "-"
    # A read-only file can survive a failed update. On the next launch reuse
    # its previous copy only if the entire content still matches.
    for previous in folder.glob("*.json"):
        if (previous.name.startswith(prefix) and not previous.is_symlink()
                and previous.is_file() and filecmp.cmp(path, previous, shallow=False)):
            return
    with path.open("rb") as source:
        backup = tempfile.NamedTemporaryFile(
            dir=folder, prefix=prefix, suffix=".json", delete=False,
        )
        try:
            with backup:
                shutil.copyfileobj(source, backup)
        except OSError:
            Path(backup.name).unlink(missing_ok=True)
            raise


def _sync_bundled_presets(user_dir: Path) -> None:
    """Refresh managed built-ins without touching legacy/custom JSON files."""
    bundled = bundled_presets_dir()
    if not bundled.is_dir():
        return

    bundled_files = {path.name: path for path in bundled.glob("*.json")}
    if not bundled_files:
        return

    # Do not discard files merely because they have a built-in's prefix.
    for path in user_dir.glob("sts2_*.json"):
        if path.name not in bundled_files and not path.is_symlink() and path.is_file():
            _backup_builtin(path)
            path.unlink()

    for filename, source in bundled_files.items():
        target = user_dir / filename
        if target.is_symlink():
            _LOG.warning("Skipping redirected built-in preset %s", target.name)
            continue
        content = source.read_bytes()
        if target.is_file():
            with target.open("rb") as existing:
                if existing.read(len(content) + 1) == content:
                    continue
            _backup_builtin(target)
        replace_bytes(target, content)
