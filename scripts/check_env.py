"""Check the Windows interpreter and pinned packages without starting hooks."""

import sys
from importlib import metadata
from pathlib import Path


def main():
    if not (3, 10) <= sys.version_info[:2] <= (3, 12) or sys.maxsize <= 2**32:
        return 1
    import tkinter  # noqa: F401 - the preview needs Tcl/Tk

    if "--interpreter" in sys.argv:
        return 0
    root = Path(__file__).resolve().parents[1]
    files = ["requirements.txt"]
    if "--build" in sys.argv:
        files.append("requirements-dev.txt")
    for filename in files:
        for line in (root / filename).read_text(encoding="utf-8").splitlines():
            if "==" not in line or line.lstrip().startswith("#"):
                continue
            package, version = line.strip().split("==")
            try:
                if metadata.version(package) != version:
                    return 1
            except metadata.PackageNotFoundError:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
