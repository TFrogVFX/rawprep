"""Builds tfrog_rawprep.pyw from src/ and writes version.json (read by the app's "Update app" button),
then the setup exe (tools/build_exe.py) if NSIS is installed.

    python tools/build.py "What changed in this version"          (--no-exe: only the app file)

Raise APP_VERSION in src/header.py.part (and $AppVersion in installer/install.ps1 for a new setup exe)
before a release. After pushing to main, every installed app can update itself with "Update app".
"""
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARTS = ["header", "core", "formats", "workers", "updates", "logo", "ui_base", "ui_dialogs", "ui_main"]
APP_FILE = "tfrog_rawprep.pyw"
# installed by "Update app" only if missing (never upgraded there - PyTorch stays the build that fits the GPU)
PIP = ["numpy", "soundfile", "demucs", "PySide6"]


def main():
    src = "".join((ROOT / "src" / f"{p}.py.part").read_text(encoding="utf-8") for p in PARTS)
    compile(src, APP_FILE, "exec")
    version = re.search(r'^APP_VERSION = "([\d.]+)"', src, re.M).group(1)
    out = ROOT / APP_FILE
    out.write_bytes(src.encode("utf-8"))
    vfile = ROOT / "version.json"
    old = json.loads(vfile.read_text(encoding="utf-8")) if vfile.exists() else {}
    args = [a for a in sys.argv[1:] if a != "--no-exe"]
    notes = args[0] if args else (old.get("notes", "") if old.get("version") == version else "")
    info = {
        "version": version,
        "file": APP_FILE,
        "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
        "notes": notes,
        "pip": PIP,
        "extra": ["icon.ico"],
    }
    if old.get("setup_sha256") and old.get("version") == version:
        info["setup_sha256"] = old["setup_sha256"]
    vfile.write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ps1 = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig")
    m = re.search(r"\$AppVersion = '([\d.]+)'", ps1)
    if m and m.group(1) != version:
        print(f"Note: installer/install.ps1 still says {m.group(1)} - the setup exe uses that number.")
    print(f"Built {APP_FILE} {version} ({out.stat().st_size // 1024} KB) + version.json")
    import shutil
    import subprocess
    if "--no-exe" not in sys.argv and shutil.which("makensis"):
        subprocess.run([sys.executable, str(ROOT / "tools" / "build_exe.py")], check=True)


if __name__ == "__main__":
    main()
