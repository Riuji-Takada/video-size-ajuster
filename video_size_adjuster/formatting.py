"""表示用の整形と、出力ファイル名の決定。"""

from __future__ import annotations

from pathlib import Path

from .config import OUTPUT_SUFFIX


def format_size(n: float) -> str:
    """バイト数を「12.3 MB」のような表記にする（1 KB = 1024 B）。"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def format_duration(sec: float) -> str:
    """秒数を「m:ss」または「h:mm:ss」にする。"""
    sec = max(int(sec), 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def default_output_path(src: Path, out_dir: Path | None = None) -> Path:
    """出力ファイルのパス。既存ファイルは上書きせず「(2)」「(3)」… を付ける。

    例: C:/videos/会議.mov → C:/videos/会議_変換後.mp4
    """
    directory = out_dir or src.parent
    base = f"{src.stem}{OUTPUT_SUFFIX}"
    candidate = directory / f"{base}.mp4"
    n = 2
    while candidate.exists():
        candidate = directory / f"{base}({n}).mp4"
        n += 1
    return candidate
