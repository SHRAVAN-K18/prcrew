"""Find the programs this tool starts."""

import os
import shutil
from pathlib import Path

# Windows looks in the current folder before PATH, and that folder may hold the code under review.
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")


def find_program(name: str) -> str | None:
    """Full path of a program on PATH, or None. A relative match is refused for the reason above."""
    found = shutil.which(name)
    return found if found and Path(found).is_absolute() else None
