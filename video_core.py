"""動画の解析・変換設定・サイズ予測・FFmpegコマンド生成を担うモジュール（UI非依存）。"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from math import gcd
from pathlib import Path

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".wmv", ".flv", ".webm",
    ".mts", ".m2ts", ".ts", ".3gp", ".mpg", ".mpeg",
}

OUTPUT_SUFFIX = "_変換後"

# 画質プリセット: (表示名, bits per pixel per frame)
# H.264 基準の値。H.265 は CODECS の係数で補正する。
QUALITY_PRESETS = [
    ("高画質", 0.12),
    ("標準（おすすめ）", 0.08),
    ("低画質（容量優先）", 0.05),
    ("最小（画質より容量）", 0.03),
]
DEFAULT_QUALITY_INDEX = 1

# コーデック: (表示名, ffmpeg エンコーダー, ビットレート係数, 追加引数)
CODECS = [
    ("H.264（互換性重視）", "libx264", 1.0, ["-preset", "medium"]),
    ("H.265 / HEVC（高圧縮・やや低速）", "libx265", 0.6,
     ["-preset", "medium", "-tag:v", "hvc1", "-x265-params", "log-level=error"]),
]

# 音声: (表示名, kbps。None は音声なし)
AUDIO_OPTIONS = [
    ("AAC 128 kbps（標準）", 128),
    ("AAC 96 kbps", 96),
    ("AAC 64 kbps（会話向け）", 64),
    ("音声なし", None),
]

STANDARD_SHORT_SIDES = [2160, 1440, 1080, 900, 720, 540, 480, 360, 240]
STANDARD_FPS = [60, 30, 24, 15]

CONTAINER_OVERHEAD = 1.01  # MP4 コンテナ分のおおよその上乗せ


@dataclass
class VideoInfo:
    path: Path
    width: int          # 回転を考慮した表示上の幅
    height: int         # 回転を考慮した表示上の高さ
    duration: float     # 秒
    fps: float
    size_bytes: int
    video_kbps: float | None
    audio_kbps: float | None
    has_audio: bool
    codec: str


@dataclass
class Resolution:
    width: int
    height: int
    label: str
    is_original: bool = False


@dataclass
class ConvertSettings:
    resolution: Resolution
    bpp: float
    fps: float | None          # None は元のまま
    audio_kbps: int | None     # None は音声なし
    codec_index: int


def find_ffmpeg() -> tuple[str | None, str | None]:
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def _parse_rate(rate: str | None) -> float:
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
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 1000 if v > 0 else None


def _rotation(stream: dict) -> int:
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


def probe(path: Path, ffprobe: str) -> VideoInfo:
    """ffprobe で動画情報を取得する。失敗時は ValueError。"""
    cmd = [ffprobe, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise ValueError(result.stderr.strip() or "動画情報を取得できませんでした。")

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("映像トラックが見つかりません。")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    if abs(_rotation(video)) % 180 == 90:
        width, height = height, width
    if width <= 0 or height <= 0:
        raise ValueError("解像度を取得できませんでした。")

    duration = float(fmt.get("duration") or video.get("duration") or 0)
    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate")) or 30.0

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


def resolution_options(width: int, height: int) -> list[Resolution]:
    """元の縦横比を厳密に保ち、かつ幅・高さが偶数になる解像度だけを返す。"""
    g = gcd(width, height)
    rw, rh = width // g, height // g
    step = 1 if (rw % 2 == 0 and rh % 2 == 0) else 2  # 偶数化に必要な倍率の刻み
    portrait = height > width

    options: list[Resolution] = []
    seen: set[tuple[int, int]] = set()

    def add_wh(w: int, h: int, label: str, is_original=False):
        if w <= 0 or h <= 0 or (w, h) in seen:
            return
        seen.add((w, h))
        options.append(Resolution(w, h, label, is_original))

    def add(m: int, label: str, is_original=False):
        add_wh(rw * m, rh * m, label, is_original)

    if width % 2 == 0 and height % 2 == 0:
        add(g, "元のサイズ", True)
    else:
        # H.264/H.265 は偶数サイズが必要なため 1px 切り詰める
        add_wh(width - width % 2, height - height % 2, "元のサイズ相当")

    short_unit = rw if portrait else rh
    short_orig = width if portrait else height
    ratio = (height / width) if portrait else (width / height)  # 長辺 / 短辺
    for target in STANDARD_SHORT_SIDES:
        if target >= short_orig:
            continue
        # 1) 縦横比が厳密に一致するサイズを優先
        m = (target // short_unit) // step * step
        short = short_unit * m
        if m > 0 and short >= target * 0.9:
            mark = "" if short == target else "相当"
            add(m, f"{target}p{mark}")
            continue
        # 2) 厳密一致がない比率（1366×768 等）は誤差 0.5% 以内の近似を許容
        long_side = round(target * ratio / 2) * 2
        if abs(long_side / target - ratio) / ratio <= 0.005:
            w, h = (target, long_side) if portrait else (long_side, target)
            add_wh(w, h, f"{target}p≈")

    # 小さい動画など候補が少ない場合は割合で補う
    if len(options) < 3:
        for pct in (75, 50, 25):
            m = int(g * pct / 100) // step * step
            add(m, f"{pct}%")

    for opt in options:
        pct = opt.width / width * 100
        opt.label = f"{opt.width} × {opt.height}　（{opt.label} / {pct:.0f}%）"
    return options


def fps_options(src_fps: float) -> list[tuple[str, float | None]]:
    opts: list[tuple[str, float | None]] = [(f"元のまま（{src_fps:.2f} fps）", None)]
    for f in STANDARD_FPS:
        if f < src_fps - 0.5:
            opts.append((f"{f} fps", float(f)))
    return opts


def target_video_kbps(info: VideoInfo, s: ConvertSettings) -> float:
    fps = s.fps or info.fps
    factor = CODECS[s.codec_index][2]
    kbps = s.bpp * factor * s.resolution.width * s.resolution.height * fps / 1000
    # 元より高いビットレートにしても画質は上がらず容量だけ増えるので上限をかける
    if info.video_kbps:
        kbps = min(kbps, info.video_kbps)
    return max(kbps, 50)


def effective_audio_kbps(info: VideoInfo, s: ConvertSettings) -> float:
    if s.audio_kbps is None or not info.has_audio:
        return 0
    if info.audio_kbps:
        return min(s.audio_kbps, info.audio_kbps)
    return s.audio_kbps


def estimate_size(info: VideoInfo, s: ConvertSettings) -> int:
    total_kbps = target_video_kbps(info, s) + effective_audio_kbps(info, s)
    return int(total_kbps * 1000 / 8 * info.duration * CONTAINER_OVERHEAD)


def default_output_path(src: Path, out_dir: Path | None = None) -> Path:
    directory = out_dir or src.parent
    base = f"{src.stem}{OUTPUT_SUFFIX}"
    candidate = directory / f"{base}.mp4"
    n = 2
    while candidate.exists():
        candidate = directory / f"{base}({n}).mp4"
        n += 1
    return candidate


def build_command(ffmpeg: str, info: VideoInfo, s: ConvertSettings, out: Path) -> list[str]:
    _, encoder, _, codec_args = CODECS[s.codec_index]
    v_kbps = int(target_video_kbps(info, s))

    filters = []
    if not s.resolution.is_original:
        filters.append(f"scale={s.resolution.width}:{s.resolution.height}:flags=lanczos")
    if s.fps:
        filters.append(f"fps={s.fps:g}")

    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(info.path),
           "-map", "0:v:0"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-c:v", encoder, *codec_args,
            "-b:v", f"{v_kbps}k", "-maxrate", f"{int(v_kbps * 1.5)}k",
            "-bufsize", f"{v_kbps * 2}k", "-pix_fmt", "yuv420p"]

    a_kbps = effective_audio_kbps(info, s)
    if a_kbps:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{int(a_kbps)}k"]
    else:
        cmd += ["-an"]

    cmd += ["-map_metadata", "0", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(out)]
    return cmd


def format_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def format_duration(sec: float) -> str:
    sec = max(int(sec), 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
