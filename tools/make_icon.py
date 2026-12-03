"""Writes icon.ico (16-256 px) and assets/icon.png from the logo drawing in src/logo.py.part.

    python tools/make_icon.py            (needs PySide6 + Pillow)
"""
import io
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ns = {}
exec(compile((ROOT / "src" / "logo.py.part").read_text(encoding="utf-8"), "logo.py.part", "exec"), ns)
paint_logo = ns["paint_logo"]
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def render(size):
    img = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(img)
    paint_logo(p, QtCore.QRectF(0, 0, size, size))
    p.end()
    return img


def png_bytes(img):
    buf = QtCore.QBuffer()
    buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main():
    from PIL import Image
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [Image.open(io.BytesIO(png_bytes(render(s)))).convert("RGBA") for s in sizes]
    big = imgs[-1]
    big.save(ROOT / "icon.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
    (ROOT / "assets").mkdir(exist_ok=True)
    render(1024).save(str(ROOT / "assets" / "icon.png"))
    print("icon.ico + assets/icon.png written")


if __name__ == "__main__":
    sys.exit(main())
