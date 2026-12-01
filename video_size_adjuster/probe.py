"""ffprobe による動画情報の読み取り。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .models import VideoInfo

# Windows で ffprobe 実行時に黒いコンソール窓が一瞬出るのを防ぐ
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def probe(path: Path, ffprobe: str) -> VideoInfo:
    """ffprobe で動画情報を取得する。

    Raises:
        ValueError: ffprobe が失敗した、映像トラックがない、解像度が取れないなど。
    """
    cmd = [ffprobe, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0:
        raise ValueError(result.stderr.strip() or "動画情報を取得できませんでした。")

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    # attached_pic はカバー画像（サムネイル）なので映像トラックとして扱わない
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("映像トラックが見つかりません。")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    # スマホ縦撮り動画などは「横長で保存 + 回転メタデータ」なので、表示上の縦横に直す
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    if abs(_rotation(video)) % 180 == 90:
        width, height = height, width
    if width <= 0 or height <= 0:
        raise ValueError("解像度を取得できませんでした。")

    duration = float(fmt.get("duration") or video.get("duration") or 0)
    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate")) or 30.0

    # 映像ビットレートがストリームに記録されていない形式（MKV など）は、
    # 全体ビットレート − 音声ビットレートで推定する
    audio_kbps = _to_kbps(audio.get("bit_rate")) if audio else None
    video_kbps = _to_kbps(video.get("bit_rate"))
    if video_kbps is None:
        total = _to_kbps(fmt.get("bit_rate"))
        if total:
            video_kbps = max(total - (audio_kbps or 0), 1)

    return VideoInfo(
        path=path, width=width, height=height, duration=duration, fps=fps,
        size_bytes=path.stat().st_size, video_kbps=video_kbps,
        audio_kbps=audio_kbps, has_audio=audio is not None,
        codec=video.get("codec_name", "?"),
    )


def _parse_rate(rate: str | None) -> float:
    """"30000/1001" や "25" のような ffprobe のフレームレート表記を float にする。不明なら 0。"""
    if not rate or rate in ("0/0", "N/A"):
        return 0.0
    if "/" in rate:
        num, den = rate.split("/", 1)
        try:
            return float(num) / float(den) if float(den) else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate)
    except ValueError:
        return 0.0


def _to_kbps(value) -> float | None:
    """bps（文字列のこともある）を kbps にする。不明・0 以下なら None。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 1000 if v > 0 else None


def _rotation(stream: dict) -> int:
    """回転角度（度）。新しい形式（side_data）と古い形式（tags.rotate）の両方に対応。"""
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                return int(float(sd["rotation"]))
            except (TypeError, ValueError):
                pass
    try:
        return int(stream.get("tags", {}).get("rotate", 0))
    except (TypeError, ValueError):
        return 0
