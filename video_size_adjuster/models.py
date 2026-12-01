"""モジュール間で受け渡すデータ構造。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Codec


@dataclass
class VideoInfo:
    """ffprobe で読み取った元動画の情報。"""

    path: Path
    width: int          # 回転を考慮した表示上の幅
    height: int         # 回転を考慮した表示上の高さ
    duration: float     # 秒
    fps: float
    size_bytes: int
    video_kbps: float | None   # 取得できなければ None
    audio_kbps: float | None   # 取得できなければ None
    has_audio: bool
    codec: str


@dataclass
class Resolution:
    """出力解像度の選択肢 1 件。"""

    width: int
    height: int
    label: str                 # 画面表示用
    is_original: bool = False  # True ならスケーリングしない


@dataclass
class ConvertSettings:
    """画面で選ばれた変換設定。"""

    resolution: Resolution
    bpp: float                 # 画質（config.QUALITY_PRESETS の値）
    fps: float | None          # None は元のまま
    audio_kbps: int | None     # None は音声なし
    codec: Codec
