"""ffmpeg / ffprobe の検出と、変換コマンドの組み立て。"""

from __future__ import annotations

import shutil
from pathlib import Path

from .config import BUFSIZE_FACTOR, MAXRATE_FACTOR
from .estimate import effective_audio_kbps, target_video_kbps
from .models import ConvertSettings, VideoInfo


def find_ffmpeg() -> tuple[str | None, str | None]:
    """PATH から ffmpeg と ffprobe を探す。見つからなければ None。"""
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def build_command(ffmpeg: str, info: VideoInfo, s: ConvertSettings, out: Path) -> list[str]:
    """変換用の ffmpeg コマンドを引数リストで返す。

    進捗は `-progress pipe:1` で標準出力に `out_time_us=...` 形式で出力される
    （gui/converter.py がこれを読んで進捗バーを更新する）。

    生成例（1920×1080 → 1280×720、H.264、音声 128k）:
        ffmpeg -hide_banner -nostdin -y -i in.mov -map 0:v:0
          -vf scale=1280:720:flags=lanczos
          -c:v libx264 -preset medium -b:v 2211k -maxrate 3316k -bufsize 4422k -pix_fmt yuv420p
          -map 0:a:0 -c:a aac -b:a 128k
          -map_metadata 0 -movflags +faststart -progress pipe:1 -nostats out.mp4
    """
    v_kbps = int(target_video_kbps(info, s))

    filters = []
    if not s.resolution.is_original:
        filters.append(f"scale={s.resolution.width}:{s.resolution.height}:flags=lanczos")
    if s.fps:
        filters.append(f"fps={s.fps:g}")

    # 入力: 最初の映像トラックだけを使う
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(info.path),
           "-map", "0:v:0"]
    if filters:
        cmd += ["-vf", ",".join(filters)]

    # 映像: 平均ビットレート指定。yuv420p は多くのプレーヤーで再生できる画素形式
    cmd += ["-c:v", s.codec.encoder, *s.codec.extra_args,
            "-b:v", f"{v_kbps}k",
            "-maxrate", f"{int(v_kbps * MAXRATE_FACTOR)}k",
            "-bufsize", f"{v_kbps * BUFSIZE_FACTOR}k",
            "-pix_fmt", "yuv420p"]

    # 音声: 最初の音声トラックを AAC に変換（または削除）
    a_kbps = effective_audio_kbps(info, s)
    if a_kbps:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{int(a_kbps)}k"]
    else:
        cmd += ["-an"]

    # メタデータ（撮影日時など）を引き継ぎ、Web 再生向けに moov を先頭に置く
    cmd += ["-map_metadata", "0", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(out)]
    return cmd
