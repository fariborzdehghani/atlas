"""Find the headless Office converter on the application host."""

import os
import shutil
from pathlib import Path


def soffice():
    installed = shutil.which("soffice") or shutil.which("libreoffice")
    if installed:
        return installed
    if os.name == "nt":
        for folder in ("ProgramFiles", "ProgramFiles(x86)"):
            path = Path(os.environ.get(folder, "C:/Program Files")) / "LibreOffice/program/soffice.exe"
            if path.is_file():
                return str(path)
    return None
