"""ドラッグ＆ドロップ受付エリア。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout


def local_paths(mime: QMimeData) -> list[Path]:
    """ドロップされたデータからローカルファイルのパスだけを取り出す。"""
    return [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]


class DropArea(QFrame):
    """ファイルのドロップを受け付ける枠。クリックするとファイル選択ダイアログを開く。"""

    def __init__(self, on_files: Callable[[list[Path]], None], on_click: Callable[[], None]):
        super().__init__()
        self._on_files = on_files
        self._on_click = on_click
        self.setAcceptDrops(True)
        self.setMinimumHeight(90)
        self.setCursor(Qt.PointingHandCursor)
        label = QLabel("ここに動画ファイルをドラッグ＆ドロップ\nまたはクリックしてファイルを選択")
        label.setAlignment(Qt.AlignCenter)
        QVBoxLayout(self).addWidget(label)
        self._set_highlight(False)

    def _set_highlight(self, on: bool):
        color = "#2d7ff9" if on else "#9aa4b2"
        bg = "rgba(45,127,249,0.08)" if on else "transparent"
        self.setStyleSheet(
            f"DropArea {{ border: 2px dashed {color}; border-radius: 8px; background: {bg}; }}")

    def mousePressEvent(self, event):
        if self.isEnabled():
            self._on_click()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self.isEnabled() and event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_highlight(True)

    def dragLeaveEvent(self, event):
        self._set_highlight(False)

    def dropEvent(self, event: QDropEvent):
        self._set_highlight(False)
        paths = local_paths(event.mimeData())
        if paths:
            self._on_files(paths)
