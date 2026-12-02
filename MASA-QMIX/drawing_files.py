"""Serve and store assembly drawing PNGs from the repo 图纸 folder."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRAWINGS = ROOT / "图纸"
STATIC_DRAWINGS = Path(__file__).resolve().parent / "frontend" / "drawings"
_SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff .\-()（）]+", re.UNICODE)


def list_pngs():
    if not DRAWINGS.is_dir():
        return []
    return sorted(path.name for path in DRAWINGS.iterdir() if path.is_file() and path.suffix.lower() == ".png")


def resolve_png(filename: str):
    name = Path(filename or "").name
    if not name or name != str(filename).replace("\\", "/").split("/")[-1]:
        return None
    if name != Path(filename).name:
        return None
    target = (DRAWINGS / name).resolve()
    try:
        target.relative_to(DRAWINGS.resolve())
    except ValueError:
        return None
    if target.suffix.lower() != ".png" or not target.is_file():
        return None
    return target


def _safe_png_name(filename: str) -> str:
    name = Path(filename or "").name.strip()
    if not name.lower().endswith(".png"):
        raise ValueError("仅支持 PNG 图纸")
    cleaned = _SAFE_NAME.sub("_", name).strip(" ._")
    if not cleaned.lower().endswith(".png"):
        cleaned = (cleaned or "drawing") + ".png"
    if cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise ValueError("图纸文件名无效")
    return cleaned


def _unique_path(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem, suffix = Path(name).stem, Path(name).suffix
    for index in range(1, 1000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise ValueError("图纸文件过多，请更换文件名")


def save_png(filename: str, data: bytes) -> str:
    if not data:
        raise ValueError("图纸内容为空")
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("图纸不能超过 20MB")
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("文件不是有效的 PNG")
    name = _safe_png_name(filename)
    DRAWINGS.mkdir(parents=True, exist_ok=True)
    STATIC_DRAWINGS.mkdir(parents=True, exist_ok=True)
    target = _unique_path(DRAWINGS, name)
    target.write_bytes(data)
    mirror = STATIC_DRAWINGS / target.name
    if mirror.exists() or mirror.is_symlink():
        mirror.unlink()
    try:
        mirror.hardlink_to(target)
    except OSError:
        mirror.write_bytes(data)
    return target.name
