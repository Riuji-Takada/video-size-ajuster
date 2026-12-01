"""解像度・フレームレートの選択肢を作る。"""

from __future__ import annotations

from math import gcd

from .config import (
    ASPECT_TOLERANCE, FALLBACK_SCALE_PERCENTS, MIN_RESOLUTION_OPTIONS,
    STANDARD_FPS, STANDARD_SHORT_SIDES,
)
from .models import Resolution


def resolution_options(width: int, height: int) -> list[Resolution]:
    """元の縦横比を保ち、かつ幅・高さが偶数になる解像度の候補を大きい順に返す。

    先頭は「元のサイズ」。H.264/H.265 は幅・高さが偶数である必要があるため、
    縦横比を厳密に保ったまま偶数になるサイズだけを選ぶ。

    例: 1920×1080（16:9）→ 1920×1080, 2560×1440 は除外（拡大しない）, 1280×720, 960×540 …
    """
    # 縦横比を最小の整数比 rw:rh で表す（1920×1080 → 16:9, g=120）
    g = gcd(width, height)
    rw, rh = width // g, height // g
    # rw・rh のどちらかが奇数なら、倍率 m を偶数にしないと幅か高さが奇数になる
    step = 1 if (rw % 2 == 0 and rh % 2 == 0) else 2
    portrait = height > width

    options: list[Resolution] = []
    seen: set[tuple[int, int]] = set()

    def add_wh(w: int, h: int, label: str, is_original=False):
        if w <= 0 or h <= 0 or (w, h) in seen:
            return
        seen.add((w, h))
        options.append(Resolution(w, h, label, is_original))

    def add(m: int, label: str, is_original=False):
        """整数比 rw:rh を m 倍したサイズを追加する（縦横比が厳密に一致する）。"""
        add_wh(rw * m, rh * m, label, is_original)

    # --- 元のサイズ
    if width % 2 == 0 and height % 2 == 0:
        add(g, "元のサイズ", True)
    else:
        # 奇数サイズの動画はそのままエンコードできないため 1px 切り詰める
        add_wh(width - width % 2, height - height % 2, "元のサイズ相当")

    # --- 標準的な解像度（1080p, 720p など）
    short_unit = rw if portrait else rh
    short_orig = width if portrait else height
    ratio = (height / width) if portrait else (width / height)  # 長辺 / 短辺
    for target in STANDARD_SHORT_SIDES:
        if target >= short_orig:
            continue  # 拡大はしない
        # 1) 縦横比が厳密に一致し、短辺が target 以下で最大のサイズ
        m = (target // short_unit) // step * step
        short = short_unit * m
        if m > 0 and short >= target * 0.9:
            mark = "" if short == target else "相当"
            add(m, f"{target}p{mark}")
            continue
        # 2) 厳密一致がない比率（1366×768 = 683:384 等）は、誤差が小さい近似サイズを許容
        long_side = round(target * ratio / 2) * 2
        if abs(long_side / target - ratio) / ratio <= ASPECT_TOLERANCE:
            w, h = (target, long_side) if portrait else (long_side, target)
            add_wh(w, h, f"{target}p≈")

    # --- 小さい動画など候補が少ない場合は割合で補う
    if len(options) < MIN_RESOLUTION_OPTIONS:
        for pct in FALLBACK_SCALE_PERCENTS:
            m = int(g * pct / 100) // step * step
            add(m, f"{pct}%")

    for opt in options:
        pct = opt.width / width * 100
        opt.label = f"{opt.width} × {opt.height}　（{opt.label} / {pct:.0f}%）"
    return options


def fps_options(src_fps: float) -> list[tuple[str, float | None]]:
    """フレームレートの候補を (表示名, fps) で返す。先頭は「元のまま」(fps=None)。

    元より高い fps は意味がないので出さない。
    """
    opts: list[tuple[str, float | None]] = [(f"元のまま（{src_fps:.2f} fps）", None)]
    for f in STANDARD_FPS:
        if f < src_fps - 0.5:  # 29.97 → 30 のような端数差は「同じ」とみなす
            opts.append((f"{f} fps", float(f)))
    return opts
