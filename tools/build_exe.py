"""Builds setup/RawPrep.exe - one exe that installs RawPrep (setup window) and afterwards just starts it.

    python tools/build.py "What changed"      (first: tfrog_rawprep.pyw + version.json)
    python tools/build_exe.py                 (needs makensis - NSIS 3 - and PySide6 + Pillow for the pictures)

The exe contains installer/install.ps1, installer/uninstall.ps1, tfrog_rawprep.pyw and icon.ico. Its version is
APP_VERSION of the app file; $AppVersion in installer/install.ps1 is set to the same number. The checksum of
the exe goes into version.json (setup_sha256), which installer/web-install.ps1 checks.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_FILE = "tfrog_rawprep.pyw"
DISPLAYNAME = "RawPrep"
DIRNAME = "tfrog_rawprep"
EXENAME = "RawPrep.exe"
STEPS = [
    ("check", "Checking ..."),
    ("python", "Step 1/7: Python 3.12"),
    ("gpu", "Step 2/7: Graphics card"),
    ("ffmpeg", "Step 3/7: FFmpeg (video tools)"),
    ("venv", "Step 4/7: Python environment"),
    ("torch", "Step 5/7: PyTorch for the AI (2-3 GB the first time - this takes a while)"),
    ("packages", "Step 6/7: Demucs, PySide6 and other packages"),
    ("app", "Step 7/7: App, AI model and shortcuts"),
]
SUBTEXT = ("Python, FFmpeg, PyTorch, Demucs, the AI model and the app are set up - "
           "the first time this takes 10-20 minutes.")


def pictures(out):
    """Side picture of the finish page (164x314) and the small header picture (150x57) as BMP."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets
    from PIL import Image
    ns = {}
    exec(compile((ROOT / "src" / "logo.py.part").read_text(encoding="utf-8"), "logo.py.part", "exec"), ns)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841

    def to_bmp(img, path):
        buf = QtCore.QBuffer()
        buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        Image.open(io.BytesIO(bytes(buf.data()))).convert("RGB").save(path, "BMP")

    side = QtGui.QImage(164, 314, QtGui.QImage.Format.Format_RGB32)
    p = QtGui.QPainter(side)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    g = QtGui.QLinearGradient(0, 0, 0, 314)
    g.setColorAt(0, QtGui.QColor("#17191d"))
    g.setColorAt(1, QtGui.QColor("#0b0c0e"))
    p.fillRect(side.rect(), g)
    ns["paint_logo"](p, QtCore.QRectF(32, 70, 100, 100))
    f = QtGui.QFont("DejaVu Sans")
    f.setPixelSize(22)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QtGui.QColor("#ececee"))
    p.drawText(QtCore.QRectF(0, 182, 164, 30), QtCore.Qt.AlignmentFlag.AlignCenter, DISPLAYNAME)
    f.setPixelSize(10)
    f.setBold(False)
    p.setFont(f)
    p.setPen(QtGui.QColor("#8b8f99"))
    p.drawText(QtCore.QRectF(0, 210, 164, 20), QtCore.Qt.AlignmentFlag.AlignCenter, "raws → edit-ready videos")
    f.setPixelSize(9)
    f.setBold(True)
    f.setLetterSpacing(QtGui.QFont.SpacingType.AbsoluteSpacing, 2.0)
    p.setFont(f)
    p.setPen(QtGui.QColor("#3a3e47"))
    p.drawText(QtCore.QRectF(0, 286, 164, 16), QtCore.Qt.AlignmentFlag.AlignCenter, "TFROG")
    p.end()
    to_bmp(side, out / "side.bmp")

    head = QtGui.QImage(150, 57, QtGui.QImage.Format.Format_RGB32)
    head.fill(QtGui.QColor("#ffffff"))
    p = QtGui.QPainter(head)
    ns["paint_logo"](p, QtCore.QRectF(96, 5, 47, 47))
    p.end()
    to_bmp(head, out / "header.bmp")


def main():
    makensis = shutil.which("makensis")
    if not makensis:
        sys.exit("makensis (NSIS 3) not found.")
    app = ROOT / APP_FILE
    if not app.is_file():
        sys.exit(f"{APP_FILE} missing - run tools/build.py first.")
    version = re.search(r'^APP_VERSION = "([\d.]+)"', app.read_text(encoding="utf-8"), re.M).group(1)
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit(f"Version must be x.y.z, not {version}")

    # installer/install.ps1 carries the same version (shown in Windows Settings > Apps)
    ps1 = ROOT / "installer" / "install.ps1"
    raw = ps1.read_bytes()
    text = raw.decode("utf-8-sig")
    new = re.sub(r"\$AppVersion = '[\d.]+'", f"$AppVersion = '{version}'", text, count=1)
    if new != text:
        ps1.write_bytes(b"\xef\xbb\xbf" + new.encode("utf-8"))
        print(f"installer/install.ps1 -> {version}")

    work = ROOT / "tools" / "_build"
    shutil.rmtree(work, ignore_errors=True)
    (work / "setup").mkdir(parents=True)
    files = {"install.ps1": ps1, "uninstall.ps1": ROOT / "installer" / "uninstall.ps1",
             APP_FILE: app, "icon.ico": ROOT / "icon.ico"}
    for name, src in files.items():
        shutil.copyfile(src, work / "setup" / name)
    pictures(work)
    out = ROOT / "setup" / EXENAME
    out.parent.mkdir(exist_ok=True)
    tpl = (ROOT / "tools" / "launcher.nsi.tpl").read_text(encoding="utf-8")
    nsi = (tpl.replace("@DISPLAYNAME@", DISPLAYNAME).replace("@DIRNAME@", DIRNAME).replace("@VERSION@", version)
           .replace("@OUTFILE@", str(out)).replace("@EXENAME@", EXENAME).replace("@ICON@", str(ROOT / "icon.ico"))
           .replace("@SIDEBMP@", str(work / "side.bmp")).replace("@HEADERBMP@", str(work / "header.bmp"))
           .replace("@SUBTEXT@", SUBTEXT)
           .replace("@FILES@", "\n".join(f'  File "{work / "setup" / n}"' for n in files))
           .replace("@STEPS@", "\n".join(f'  !insertmacro STEP "{k}" "{t}"' for k, t in STEPS)))
    nsi_path = work / "RawPrep.nsi"
    nsi_path.write_text(nsi, encoding="utf-8-sig")
    r = subprocess.run([makensis, "-V2", str(nsi_path)], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-3000:], r.stderr[-3000:])
        sys.exit("makensis failed")
    shutil.rmtree(work, ignore_errors=True)

    vfile = ROOT / "version.json"
    info = json.loads(vfile.read_text(encoding="utf-8"))
    if info.get("version") != version:
        print(f"Note: version.json says {info.get('version')} - run tools/build.py first.")
    info["setup_sha256"] = hashlib.sha256(out.read_bytes()).hexdigest()
    vfile.write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Built setup/{EXENAME} {version} ({out.stat().st_size // 1024} KB), setup_sha256 in version.json")


if __name__ == "__main__":
    main()
