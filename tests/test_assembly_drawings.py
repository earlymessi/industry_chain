import sys
from pathlib import Path

_MASA = Path(__file__).resolve().parents[1] / "MASA-QMIX"
if str(_MASA) not in sys.path:
    sys.path.insert(0, str(_MASA))

import pytest

from drawing_files import DRAWINGS, STATIC_DRAWINGS, list_pngs, resolve_png, save_png


def test_drawings_folder_lists_png():
    files = list_pngs()
    assert files
    assert all(name.lower().endswith(".png") for name in files)
    assert (DRAWINGS / files[0]).is_file()


def test_resolve_png_rejects_path_escape():
    assert resolve_png("../README.md") is None
    assert resolve_png("not-a-drawing.png") is None
    name = list_pngs()[0]
    assert resolve_png(name) == (DRAWINGS / name).resolve()


def test_save_png_rejects_non_png_and_writes_mirror(tmp_path, monkeypatch):
    drawings = tmp_path / "图纸"
    static = tmp_path / "static"
    drawings.mkdir()
    static.mkdir()
    monkeypatch.setattr("drawing_files.DRAWINGS", drawings)
    monkeypatch.setattr("drawing_files.STATIC_DRAWINGS", static)
    with pytest.raises(ValueError, match="PNG"):
        save_png("a.txt", b"not-png")
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
    name = save_png("样例图纸.png", png)
    assert name.endswith(".png")
    assert (drawings / name).read_bytes() == png
    assert (static / name).is_file()
