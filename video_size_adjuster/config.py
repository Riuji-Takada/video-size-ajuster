"""プリセットと定数。

画面に出る選択肢や、サイズ予測の係数はすべてここで定義しています。
挙動を調整したいときは、まずこのファイルを見てください。
"""

from __future__ import annotations

from typing import NamedTuple


class QualityPreset(NamedTuple):
    label: str
    bpp: float
    """bits per pixel per frame（1画素・1フレームあたりのビット数）。H.264 基準の値。"""


class Codec(NamedTuple):
    label: str
    encoder: str
    """ffmpeg の -c:v に渡すエンコーダー名。"""
    bitrate_factor: float
    """H.264 と同等の画質を得るのに必要なビットレートの比率。"""
    extra_args: list[str]
    """エンコーダー固有の追加引数。"""


class AudioOption(NamedTuple):
    label: str
    kbps: int | None
    """None は音声なし。"""


# ---------------------------------------------------------------- 入出力
# ファイル選択ダイアログ・ドラッグ＆ドロップで受け付ける拡張子
VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".wmv", ".flv", ".webm",
    ".mts", ".m2ts", ".ts", ".3gp", ".mpg", ".mpeg",
}

# 出力ファイル名: 「元の名前 + OUTPUT_SUFFIX + .mp4」
OUTPUT_SUFFIX = "_変換後"

# ---------------------------------------------------------------- 画質
QUALITY_PRESETS = [
    QualityPreset("高画質", 0.12),
    QualityPreset("標準（おすすめ）", 0.08),
    QualityPreset("低画質（容量優先）", 0.05),
    QualityPreset("最小（画質より容量）", 0.03),
]
DEFAULT_QUALITY_INDEX = 1

# ---------------------------------------------------------------- 映像コーデック
CODECS = [
    Codec("H.264（互換性重視）", "libx264", 1.0, ["-preset", "medium"]),
    Codec("H.265 / HEVC（高圧縮・やや低速）", "libx265", 0.6,
          # hvc1 タグを付けると macOS / iOS の標準プレーヤーでも再生できる
          ["-preset", "medium", "-tag:v", "hvc1", "-x265-params", "log-level=error"]),
]

# ---------------------------------------------------------------- 音声
AUDIO_OPTIONS = [
    AudioOption("AAC 128 kbps（標準）", 128),
    AudioOption("AAC 96 kbps", 96),
    AudioOption("AAC 64 kbps（会話向け）", 64),
    AudioOption("音声なし", None),
]

# ---------------------------------------------------------------- 解像度・フレームレート候補
# 短辺の長さ（横長なら高さ、縦長なら幅）。元動画より小さいものだけ候補に出す。
STANDARD_SHORT_SIDES = [2160, 1440, 1080, 900, 720, 540, 480, 360, 240]
# 元動画より低いものだけ候補に出す。
STANDARD_FPS = [60, 30, 24, 15]
# 縦横比が厳密に一致するサイズがないとき、近似サイズとして許容する比率の誤差
ASPECT_TOLERANCE = 0.005
# 候補がこれより少なければ「75% / 50% / 25%」で補う
MIN_RESOLUTION_OPTIONS = 3
FALLBACK_SCALE_PERCENTS = (75, 50, 25)

# ---------------------------------------------------------------- サイズ予測・エンコード
CONTAINER_OVERHEAD = 1.01   # MP4 コンテナ分のおおよその上乗せ
MIN_VIDEO_KBPS = 50         # 目標ビットレートの下限
MAXRATE_FACTOR = 1.5        # -maxrate = 目標 × この値（瞬間的なビットレートの上限）
BUFSIZE_FACTOR = 2          # -bufsize = 目標 × この値
