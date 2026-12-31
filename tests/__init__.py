"""Project test package."""

import os
import sys

# The suite drives callbacks directly. Importing pynput on a headless Linux
# machine must not try to open an X connection.
if sys.platform != "win32":
    os.environ.setdefault("PYNPUT_BACKEND", "dummy")
