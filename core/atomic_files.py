"""Replace files only after a successful write to a private, adjacent temporary file."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator


@contextmanager
def atomic_writer(target: Path) -> Iterator[BinaryIO]:
    handle = tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            yield handle
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def replace_bytes(target: Path, content: bytes) -> None:
    with atomic_writer(target) as handle:
        handle.write(content)
