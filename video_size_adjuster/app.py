"""アプリの起動処理。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from .ffmpeg import find_ffmpeg
from .gui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    app = QApplication(argv)
    app.setStyle("Fusion")

    ffmpeg, ffprobe = find_ffmpeg()
    if not ffmpeg or not ffprobe:
        QMessageBox.critical(
            None, "FFmpeg が見つかりません",
            "ffmpeg / ffprobe が見つかりません。\nインストールして PATH を通してください。\n\n"
            "例: winget install Gyan.FFmpeg")
        return 1

    win = MainWindow(ffmpeg, ffprobe)
    win.show()
    # コマンドライン引数で渡されたファイル（run.bat に動画をドロップした場合など）を読み込む
    files = [Path(a) for a in argv[1:]]
    if files:
        win.load_files(files)
    return app.exec()
