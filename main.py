"""動画サイズ調整ツール - PySide6 GUI"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar,
    QPushButton, QVBoxLayout, QWidget,
)

import video_core as vc

FILE_FILTER = "動画ファイル ({});;すべてのファイル (*.*)".format(
    " ".join(f"*{ext}" for ext in sorted(vc.VIDEO_EXTENSIONS)))


class DropArea(QFrame):
    """ドラッグ＆ドロップ受付エリア（クリックでファイル選択も可）。"""

    def __init__(self, on_file, on_click):
        super().__init__()
        self._on_file = on_file
        self._on_click = on_click
        self.setAcceptDrops(True)
        self.setMinimumHeight(90)
        self.setCursor(Qt.PointingHandCursor)
        self._label = QLabel("ここに動画ファイルをドラッグ＆ドロップ\nまたはクリックしてファイルを選択")
        self._label.setAlignment(Qt.AlignCenter)
        layout = QVBoxLayout(self)
        layout.addWidget(self._label)
        self._set_style(False)

    def _set_style(self, hover: bool):
        color = "#2d7ff9" if hover else "#9aa4b2"
        bg = "rgba(45,127,249,0.08)" if hover else "transparent"
        self.setStyleSheet(
            f"DropArea {{ border: 2px dashed {color}; border-radius: 8px; background: {bg}; }}")

    def mousePressEvent(self, event):
        if self.isEnabled():
            self._on_click()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self.isEnabled() and event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_style(True)

    def dragLeaveEvent(self, event):
        self._set_style(False)

    def dropEvent(self, event: QDropEvent):
        self._set_style(False)
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._on_file(paths)


class MainWindow(QMainWindow):
    def __init__(self, ffmpeg: str, ffprobe: str):
        super().__init__()
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.info: vc.VideoInfo | None = None
        self.output_dir: Path | None = None   # None = 元ファイルと同じ場所
        self.output_path: Path | None = None
        self.process: QProcess | None = None
        self._stdout_buf = ""
        self._stderr_tail: list[str] = []
        self._start_time = 0.0
        self._cancelled = False

        self.setWindowTitle("動画サイズ調整ツール")
        self.resize(640, 680)
        self._build_ui()
        self._set_video_loaded(False)

    # ---------- UI 構築 ----------
    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)

        self.drop_area = DropArea(self.load_files, self.browse_input)
        layout.addWidget(self.drop_area)

        # 元動画情報
        info_box = QGroupBox("元の動画")
        info_form = QFormLayout(info_box)
        self.lbl_name = QLabel("-")
        self.lbl_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_name.setWordWrap(True)
        self.lbl_spec = QLabel("-")
        self.lbl_size = QLabel("-")
        info_form.addRow("ファイル:", self.lbl_name)
        info_form.addRow("映像:", self.lbl_spec)
        info_form.addRow("サイズ:", self.lbl_size)
        layout.addWidget(info_box)

        # 変換設定
        set_box = QGroupBox("変換設定")
        set_form = QFormLayout(set_box)
        self.cmb_res = QComboBox()
        self.cmb_quality = QComboBox()
        for name, _ in vc.QUALITY_PRESETS:
            self.cmb_quality.addItem(name)
        self.cmb_quality.setCurrentIndex(vc.DEFAULT_QUALITY_INDEX)
        self.cmb_fps = QComboBox()
        self.cmb_audio = QComboBox()
        for name, _ in vc.AUDIO_OPTIONS:
            self.cmb_audio.addItem(name)
        self.cmb_codec = QComboBox()
        for name, *_ in vc.CODECS:
            self.cmb_codec.addItem(name)
        set_form.addRow("解像度（縦横比固定）:", self.cmb_res)
        set_form.addRow("画質:", self.cmb_quality)
        set_form.addRow("フレームレート:", self.cmb_fps)
        set_form.addRow("音声:", self.cmb_audio)
        set_form.addRow("形式:", self.cmb_codec)
        for cmb in (self.cmb_res, self.cmb_quality, self.cmb_fps, self.cmb_audio, self.cmb_codec):
            cmb.currentIndexChanged.connect(self.update_estimate)
        layout.addWidget(set_box)

        # 出力先
        out_box = QGroupBox("出力先")
        out_layout = QVBoxLayout(out_box)
        row = QHBoxLayout()
        self.txt_output = QLineEdit()
        self.txt_output.setReadOnly(True)
        self.btn_out_browse = QPushButton("変更...")
        self.btn_out_browse.clicked.connect(self.browse_output)
        self.btn_out_reset = QPushButton("元と同じ場所")
        self.btn_out_reset.clicked.connect(self.reset_output)
        row.addWidget(self.txt_output, 1)
        row.addWidget(self.btn_out_browse)
        row.addWidget(self.btn_out_reset)
        out_layout.addLayout(row)
        layout.addWidget(out_box)

        # 予測サイズ
        self.lbl_estimate = QLabel("予想サイズ: -")
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        self.lbl_estimate.setFont(f)
        self.lbl_estimate.setAlignment(Qt.AlignCenter)
        self.lbl_estimate_note = QLabel("")
        self.lbl_estimate_note.setAlignment(Qt.AlignCenter)
        self.lbl_estimate_note.setStyleSheet("color: #6b7280;")
        layout.addWidget(self.lbl_estimate)
        layout.addWidget(self.lbl_estimate_note)

        # 進捗
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setFormat("%p%")
        self.progress.setValue(0)
        self.lbl_status = QLabel("動画を選択してください。")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.progress)
        layout.addWidget(self.lbl_status)

        # ボタン
        btns = QHBoxLayout()
        self.btn_open_folder = QPushButton("出力フォルダを開く")
        self.btn_open_folder.clicked.connect(self.open_output_folder)
        self.btn_open_folder.setEnabled(False)
        self.btn_cancel = QPushButton("キャンセル")
        self.btn_cancel.clicked.connect(self.cancel_convert)
        self.btn_cancel.setEnabled(False)
        self.btn_start = QPushButton("変換開始")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.setStyleSheet("font-weight: bold;")
        self.btn_start.clicked.connect(self.start_convert)
        btns.addWidget(self.btn_open_folder)
        btns.addStretch(1)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_start)
        layout.addLayout(btns)

        self.setCentralWidget(root)
        self.setAcceptDrops(True)

    # ウィンドウ全体でもドロップを受け付ける
    def dragEnterEvent(self, event: QDragEnterEvent):
        if self.process is None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.load_files(paths)

    # ---------- 入力 ----------
    def browse_input(self):
        start = str(self.info.path.parent) if self.info else ""
        path, _ = QFileDialog.getOpenFileName(self, "動画ファイルを選択", start, FILE_FILTER)
        if path:
            self.load_files([Path(path)])

    def load_files(self, paths: list[Path]):
        if self.process is not None:
            return
        videos = [p for p in paths if p.is_file() and p.suffix.lower() in vc.VIDEO_EXTENSIONS]
        if not videos:
            QMessageBox.warning(self, "読み込みエラー", "対応している動画ファイルではありません。")
            return
        if len(paths) > 1:
            QMessageBox.information(self, "お知らせ", f"複数ファイルが指定されたため、先頭の1件を読み込みます。\n{videos[0].name}")
        self.load_video(videos[0])

    def load_video(self, path: Path):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = vc.probe(path, self.ffprobe)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "読み込みエラー", f"動画を解析できませんでした。\n\n{e}")
            return
        QApplication.restoreOverrideCursor()

        self.info = info
        self.lbl_name.setText(str(path))
        br = f" / {info.video_kbps:,.0f} kbps" if info.video_kbps else ""
        audio = "音声あり" if info.has_audio else "音声なし"
        self.lbl_spec.setText(
            f"{info.width} × {info.height} / {info.fps:.2f} fps / {info.codec}{br} / "
            f"{vc.format_duration(info.duration)} / {audio}")
        self.lbl_size.setText(vc.format_size(info.size_bytes))

        for cmb in (self.cmb_res, self.cmb_fps):
            cmb.blockSignals(True)
            cmb.clear()
        self.resolutions = vc.resolution_options(info.width, info.height)
        for r in self.resolutions:
            self.cmb_res.addItem(r.label)
        # 初期値: 元より1段小さい解像度（なければ元のサイズ）
        self.cmb_res.setCurrentIndex(1 if len(self.resolutions) > 1 else 0)
        self.fps_list = vc.fps_options(info.fps)
        for label, _ in self.fps_list:
            self.cmb_fps.addItem(label)
        for cmb in (self.cmb_res, self.cmb_fps):
            cmb.blockSignals(False)
        self.cmb_audio.setEnabled(info.has_audio)

        self.progress.setValue(0)
        self.btn_open_folder.setEnabled(False)
        self.lbl_status.setText("設定を選んで「変換開始」を押してください。")
        self._set_video_loaded(True)
        self.refresh_output_path()
        self.update_estimate()

    # ---------- 出力先 ----------
    def browse_output(self):
        start = str(self.output_dir or (self.info.path.parent if self.info else ""))
        d = QFileDialog.getExistingDirectory(self, "出力先フォルダを選択", start)
        if d:
            self.output_dir = Path(d)
            self.refresh_output_path()

    def reset_output(self):
        self.output_dir = None
        self.refresh_output_path()

    def refresh_output_path(self):
        if not self.info:
            self.txt_output.setText("")
            return
        self.output_path = vc.default_output_path(self.info.path, self.output_dir)
        self.txt_output.setText(str(self.output_path))
        self.txt_output.setToolTip(str(self.output_path))
        self.btn_out_reset.setEnabled(self.output_dir is not None and self.process is None)

    # ---------- 設定・予測 ----------
    def current_settings(self) -> vc.ConvertSettings:
        return vc.ConvertSettings(
            resolution=self.resolutions[self.cmb_res.currentIndex()],
            bpp=vc.QUALITY_PRESETS[self.cmb_quality.currentIndex()][1],
            fps=self.fps_list[self.cmb_fps.currentIndex()][1],
            audio_kbps=vc.AUDIO_OPTIONS[self.cmb_audio.currentIndex()][1],
            codec_index=self.cmb_codec.currentIndex(),
        )

    def update_estimate(self):
        if not self.info or self.cmb_res.currentIndex() < 0 or self.cmb_fps.currentIndex() < 0:
            return
        s = self.current_settings()
        est = vc.estimate_size(self.info, s)
        orig = self.info.size_bytes
        ratio = (1 - est / orig) * 100 if orig else 0
        if ratio > 0:
            self.lbl_estimate.setText(f"予想サイズ: 約 {vc.format_size(est)}　（{ratio:.0f}% 削減）")
            self.lbl_estimate.setStyleSheet("color: #15803d;")
        else:
            self.lbl_estimate.setText(f"予想サイズ: 約 {vc.format_size(est)}　（削減効果なし）")
            self.lbl_estimate.setStyleSheet("color: #b45309;")
        v = vc.target_video_kbps(self.info, s)
        a = vc.effective_audio_kbps(self.info, s)
        self.lbl_estimate_note.setText(
            f"映像 {v:,.0f} kbps + 音声 {a:,.0f} kbps で計算（実際の結果は ±10% 程度ずれることがあります）")

    # ---------- 変換 ----------
    def start_convert(self):
        if not self.info or self.process is not None:
            return
        self.refresh_output_path()
        out = self.output_path
        if not out.parent.exists():
            QMessageBox.warning(self, "出力先エラー", "出力先フォルダが存在しません。")
            return
        cmd = vc.build_command(self.ffmpeg, self.info, self.current_settings(), out)

        self._stdout_buf = ""
        self._stderr_tail = []
        self._cancelled = False
        self._start_time = time.monotonic()
        self.progress.setValue(0)
        self.lbl_status.setText("変換を開始しています...")
        self.btn_open_folder.setEnabled(False)
        self._set_running(True)

        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._on_stdout)
        self.process.readyReadStandardError.connect(self._on_stderr)
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_process_error)
        self.process.start(cmd[0], cmd[1:])

    def _on_stdout(self):
        self._stdout_buf += bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        *lines, self._stdout_buf = self._stdout_buf.split("\n")
        for line in lines:
            key, _, value = line.strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and value.isdigit():
                self._update_progress(int(value) / 1_000_000)

    def _update_progress(self, done_sec: float):
        total = self.info.duration
        if total <= 0:
            return
        ratio = min(done_sec / total, 1.0)
        self.progress.setValue(int(ratio * 1000))
        elapsed = time.monotonic() - self._start_time
        if ratio > 0.01:
            remain = elapsed / ratio - elapsed
            self.lbl_status.setText(
                f"変換中... {vc.format_duration(done_sec)} / {vc.format_duration(total)}　"
                f"経過 {vc.format_duration(elapsed)}・残り約 {vc.format_duration(remain)}")

    def _on_stderr(self):
        text = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        self._stderr_tail = (self._stderr_tail + text.splitlines())[-15:]

    def _on_process_error(self, error):
        if error == QProcess.FailedToStart:
            self.lbl_status.setText("FFmpeg を起動できませんでした。")
            self._cleanup_process()

    def _on_finished(self, exit_code: int, _status):
        out = self.output_path
        if self._cancelled:
            self._remove_partial(out)
            self.progress.setValue(0)
            self.lbl_status.setText("キャンセルしました。")
        elif exit_code == 0 and out.exists():
            self.progress.setValue(1000)
            new_size = out.stat().st_size
            orig = self.info.size_bytes
            ratio = (1 - new_size / orig) * 100 if orig else 0
            elapsed = time.monotonic() - self._start_time
            self.lbl_status.setText(
                f"完了しました（{vc.format_duration(elapsed)}）: {vc.format_size(orig)} → "
                f"{vc.format_size(new_size)}（{ratio:.0f}% 削減）\n{out}")
            self.btn_open_folder.setEnabled(True)
            self._last_output = out
        else:
            self._remove_partial(out)
            self.progress.setValue(0)
            detail = "\n".join(self._stderr_tail[-8:])
            self.lbl_status.setText("変換に失敗しました。")
            QMessageBox.critical(self, "変換エラー", f"変換に失敗しました（終了コード {exit_code}）。\n\n{detail}")
        self._cleanup_process()

    def cancel_convert(self):
        if self.process is None:
            return
        self._cancelled = True
        self.lbl_status.setText("キャンセル中...")
        self.process.kill()

    def _cleanup_process(self):
        if self.process is not None:
            self.process.deleteLater()
        self.process = None
        self._set_running(False)
        self.refresh_output_path()  # 次回用に重複しないファイル名へ更新

    def _remove_partial(self, path: Path | None, retries: int = 10):
        """途中まで書かれた出力を削除する（終了直後はロックが残るので再試行）。"""
        if not path or not path.exists():
            return
        try:
            path.unlink()
        except OSError:
            if retries > 0:
                QTimer.singleShot(300, lambda: self._remove_partial(path, retries - 1))

    def open_output_folder(self):
        target = getattr(self, "_last_output", None)
        if target and target.exists():
            os.system(f'explorer /select,"{target}"')
        elif self.output_path:
            os.startfile(self.output_path.parent)

    # ---------- 状態制御 ----------
    def _set_video_loaded(self, loaded: bool):
        for w in (self.cmb_res, self.cmb_quality, self.cmb_fps, self.cmb_codec,
                  self.btn_out_browse, self.btn_start):
            w.setEnabled(loaded)
        self.cmb_audio.setEnabled(loaded and bool(self.info and self.info.has_audio))
        self.btn_out_reset.setEnabled(loaded and self.output_dir is not None)

    def _set_running(self, running: bool):
        self._set_video_loaded(not running)
        self.drop_area.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        if running:
            self.btn_start.setEnabled(False)

    def closeEvent(self, event):
        if self.process is not None:
            ans = QMessageBox.question(self, "確認", "変換中です。中止して終了しますか？")
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            self._cancelled = True
            self.process.kill()
            self.process.waitForFinished(3000)
            for _ in range(10):  # アプリ終了後はタイマーが動かないので同期的に削除を試みる
                try:
                    if self.output_path and self.output_path.exists():
                        self.output_path.unlink()
                    break
                except OSError:
                    time.sleep(0.3)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    ffmpeg, ffprobe = vc.find_ffmpeg()
    if not ffmpeg or not ffprobe:
        QMessageBox.critical(None, "FFmpeg が見つかりません",
                             "ffmpeg / ffprobe が見つかりません。\nインストールして PATH を通してください。")
        return 1
    win = MainWindow(ffmpeg, ffprobe)
    win.show()
    # コマンドライン引数（ファイルを exe/bat にドロップした場合など）
    args = [Path(a) for a in sys.argv[1:]]
    if args:
        win.load_files(args)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
