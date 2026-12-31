"""Check the Windows interpreter and pinned packages without starting hooks."""

import sys
from importlib import metadata
from pathlib import Path


def main():
    if not (3, 10) <= sys.version_info[:2] <= (3, 15) or sys.maxsize <= 2**32:
        return 1
    import tkinter  # noqa: F401 - the preview needs Tcl/Tk

    if "--interpreter" in sys.argv:
        return 0
    try:
        from packaging.requirements import Requirement
    except ImportError:
        return 1
    root = Path(__file__).resolve().parents[1]
    files = ["requirements.txt"]
    if "--build" in sys.argv:
        files.append("requirements-dev.txt")
    for filename in files:
        for line in (root / filename).read_text(encoding="utf-8").splitlines():
            if "==" not in line or line.lstrip().startswith("#"):
                continue
            requirement = Requirement(line.strip())
            if requirement.marker and not requirement.marker.evaluate():
                continue
            try:
                if metadata.version(requirement.name) not in requirement.specifier:
                    return 1
            except metadata.PackageNotFoundError:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
