# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Script di build standalone (.exe) per PC Agent AI tramite PyInstaller."""

import os
import shutil
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY_SCRIPT = os.path.join(BASE_DIR, "modules", "agent_win11.py")
ICON_PATH = os.path.join(BASE_DIR, "doc", "assets", "icon.ico")
DIST_DIR = os.path.join(BASE_DIR, "dist")


def build_standalone_exe(onefile: bool = False) -> int:
    """Costruisce l'eseguibile standalone Windows in dist/ usando PyInstaller."""
    if not shutil.which("pyinstaller") and subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        capture_output=True,
        check=False,
    ).returncode != 0:
        print("PyInstaller non installato. Esegui: pip install pyinstaller")
        return 1

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        "PC_Agent_AI",
        "--onefile" if onefile else "--onedir",
        "--paths",
        BASE_DIR,
        "--add-data",
        f"{os.path.join(BASE_DIR, 'doc', 'assets')};doc/assets",
        "--add-data",
        f"{os.path.join(BASE_DIR, 'config', '.env.example')};config",
    ]
    if os.path.isfile(ICON_PATH):
        cmd.extend(["--icon", ICON_PATH])
    cmd.append(ENTRY_SCRIPT)

    print("Avvio build PyInstaller:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=BASE_DIR, check=False)
    if res.returncode == 0:
        print(f"Build completata in: {DIST_DIR}")
    return res.returncode


if __name__ == "__main__":
    use_onefile = "--onefile" in sys.argv[1:]
    raise SystemExit(build_standalone_exe(onefile=use_onefile))
