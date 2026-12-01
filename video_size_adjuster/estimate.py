"""目標ビットレートと予想ファイルサイズの計算。

考え方:
    映像ビットレート[kbps] = 画質(bpp) × コーデック係数 × 幅 × 高さ × fps / 1000
    予想サイズ[byte]       = (映像 + 音声)[kbps] × 1000 / 8 × 再生秒数 × コンテナ係数

ffmpeg には同じ目標ビットレートを -b:v で渡すため、予想と実際の差は通常数%に収まる。
"""

from __future__ import annotations

from .config import CONTAINER_OVERHEAD, MIN_VIDEO_KBPS
from .models import ConvertSettings, VideoInfo


def target_video_kbps(info: VideoInfo, s: ConvertSettings) -> float:
    """エンコード時に指定する映像の目標ビットレート（kbps）。"""
    fps = s.fps or info.fps
    kbps = s.bpp * s.codec.bitrate_factor * s.resolution.width * s.resolution.height * fps / 1000
    # 元より高いビットレートにしても画質は上がらず容量だけ増えるので上限をかける
    if info.video_kbps:
        kbps = min(kbps, info.video_kbps)
    return max(kbps, MIN_VIDEO_KBPS)


def effective_audio_kbps(info: VideoInfo, s: ConvertSettings) -> float:
    """実際に使う音声ビットレート（kbps）。音声なしなら 0。元より高くはしない。"""
    if s.audio_kbps is None or not info.has_audio:
        return 0
    if info.audio_kbps:
        return min(s.audio_kbps, info.audio_kbps)
    return s.audio_kbps


def estimate_size(info: VideoInfo, s: ConvertSettings) -> int:
    """変換後の予想ファイルサイズ（バイト）。"""
    total_kbps = target_video_kbps(info, s) + effective_audio_kbps(info, s)
    return int(total_kbps * 1000 / 8 * info.duration * CONTAINER_OVERHEAD)
