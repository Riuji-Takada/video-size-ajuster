"""メインウィンドウ。

この画面は「入力を受け取って各モジュールを呼び、結果を表示する」だけを担当する。
計算やコマンド生成は video_size_adjuster 直下のモジュール、
ffmpeg の実行管理は gui/converter.py にある。

画面の上から順に:
    ドロップエリア → 元の動画 → 変換設定 → 出力先 → 予想サイズ → 進捗 → ボタン
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from .. import config
from ..estimate import effective_audio_kbps, estimate_size, target_video_kbps
from ..ffmpeg import build_command
from ..formatting import default_output_path, format_duration, format_size
from ..models import ConvertSettings, Resolution, VideoInfo
from ..probe import probe
from ..resolution import fps_options, resolution_options
from .converter import Converter
from .drop_area import DropArea, local_paths

FILE_FILTER = "動画ファイル ({});;すべてのファイル (*.*)".format(
    " ".join(f"*{ext}" for ext in sorted(config.VIDEO_EXTENSIONS)))

PROGRESS_MAX = 1000         # 進捗バーの分解能（0.1% 単位）
COLOR_GOOD = "#15803d"      # 予想サイズ: 削減できる
COLOR_WARN = "#b45309"      # 予想サイズ: 削減できない
COLOR_NOTE = "#6b7280"


class MainWindow(QMainWindow):
    def __init__(self, ffmpeg: str, ffprobe: str):
        super().__init__()
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe

        # 状態
        self.info: VideoInfo | None = None          # 読み込んだ元動画
        self.resolutions: list[Resolution] = []     # cmb_res の各項目に対応
        self.fps_list: list[tuple[str, float | None]] = []  # cmb_fps の各項目に対応
        self.output_dir: Path | None = None         # None = 元ファイルと同じ場所
        self.output_path: Path | None = None        # 次の変換の出力先
        self.last_output: Path | None = None        # 直近で変換が完了したファイル

        self.converter = Converter(self)
        self.converter.progress.connect(self._on_progress)
        self.converter.succeeded.connect(self._on_succeeded)
        self.converter.failed.connect(self._on_failed)
        self.converter.cancelled.connect(self._on_cancelled)

        self.setWindowTitle("動画サイズ調整ツール")
        self.resize(640, 680)
        self._build_ui()
        self._set_video_loaded(False)

    # ================================================================ UI 構築
    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)

        self.drop_area = DropArea(self.load_files, self.browse_input)
        layout.addWidget(self.drop_area)
        layout.addWidget(self._build_info_box())
        layout.addWidget(self._build_settings_box())
        layout.addWidget(self._build_output_box())
        self._build_estimate(layout)
        self._build_progress(layout)
        layout.addLayout(self._build_buttons())

        self.setCentralWidget(root)
        self.setAcceptDrops(True)  # ドロップエリア以外に落としても受け付ける

    def _build_info_box(self) -> QGroupBox:
        box = QGroupBox("元の動画")
        form = QFormLayout(box)
        self.lbl_name = QLabel("-")
        self.lbl_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_name.setWordWrap(True)
        self.lbl_spec = QLabel("-")
        self.lbl_size = QLabel("-")
        form.addRow("ファイル:", self.lbl_name)
        form.addRow("映像:", self.lbl_spec)
        form.addRow("サイズ:", self.lbl_size)
        return box

    def _build_settings_box(self) -> QGroupBox:
        box = QGroupBox("変換設定")
        form = QFormLayout(box)
        # 解像度・フレームレートは動画ごとに候補が変わるので load_video で埋める
        self.cmb_res = QComboBox()
        self.cmb_fps = QComboBox()
        self.cmb_quality = QComboBox()
        self.cmb_quality.addItems([p.label for p in config.QUALITY_PRESETS])
        self.cmb_quality.setCurrentIndex(config.DEFAULT_QUALITY_INDEX)
        self.cmb_audio = QComboBox()
        self.cmb_audio.addItems([a.label for a in config.AUDIO_OPTIONS])
        self.cmb_codec = QComboBox()
        self.cmb_codec.addItems([c.label for c in config.CODECS])

        form.addRow("解像度（縦横比固定）:", self.cmb_res)
        form.addRow("画質:", self.cmb_quality)
        form.addRow("フレームレート:", self.cmb_fps)
        form.addRow("音声:", self.cmb_audio)
        form.addRow("形式:", self.cmb_codec)
        for cmb in self._setting_combos():
            cmb.currentIndexChanged.connect(self.update_estimate)
        return box

    def _build_output_box(self) -> QGroupBox:
        box = QGroupBox("出力先")
        row = QHBoxLayout(box)
        self.txt_output = QLineEdit()
        self.txt_output.setReadOnly(True)
        self.btn_out_browse = QPushButton("変更...")
        self.btn_out_browse.clicked.connect(self.browse_output)
        self.btn_out_reset = QPushButton("元と同じ場所")
        self.btn_out_reset.clicked.connect(self.reset_output)
        row.addWidget(self.txt_output, 1)
        row.addWidget(self.btn_out_browse)
        row.addWidget(self.btn_out_reset)
        return box

    def _build_estimate(self, layout: QVBoxLayout):
        self.lbl_estimate = QLabel("予想サイズ: -")
        font = QFont()
        font.setPointSize(13)
        font.setBold(True)
        self.lbl_estimate.setFont(font)
        self.lbl_estimate.setAlignment(Qt.AlignCenter)
        self.lbl_estimate_note = QLabel("")
        self.lbl_estimate_note.setAlignment(Qt.AlignCenter)
        self.lbl_estimate_note.setStyleSheet(f"color: {COLOR_NOTE};")
        layout.addWidget(self.lbl_estimate)
        layout.addWidget(self.lbl_estimate_note)

    def _build_progress(self, layout: QVBoxLayout):
        self.progress = QProgressBar()
        self.progress.setRange(0, PROGRESS_MAX)
        self.progress.setFormat("%p%")
        self.progress.setValue(0)
        self.lbl_status = QLabel("動画を選択してください。")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.progress)
        layout.addWidget(self.lbl_status)

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.btn_open_folder = QPushButton("出力フォルダを開く")
        self.btn_open_folder.clicked.connect(self.open_output_folder)
        self.btn_open_folder.setEnabled(False)
        self.btn_cancel = QPushButton("キャンセル")
        self.btn_cancel.clicked.connect(self.converter.cancel)
        self.btn_cancel.clicked.connect(lambda: self.lbl_status.setText("キャンセル中..."))
        self.btn_cancel.setEnabled(False)
        self.btn_start = QPushButton("変換開始")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.setStyleSheet("font-weight: bold;")
        self.btn_start.clicked.connect(self.start_convert)
        row.addWidget(self.btn_open_folder)
        row.addStretch(1)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_start)
        return row

    def _setting_combos(self) -> tuple[QComboBox, ...]:
        return (self.cmb_res, self.cmb_quality, self.cmb_fps, self.cmb_audio, self.cmb_codec)

    # ================================================================ 入力
    def dragEnterEvent(self, event: QDragEnterEvent):
        if not self.converter.is_running and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        paths = local_paths(event.mimeData())
        if paths:
            self.load_files(paths)

    def browse_input(self):
        start = str(self.info.path.parent) if self.info else ""
        path, _ = QFileDialog.getOpenFileName(self, "動画ファイルを選択", start, FILE_FILTER)
        if path:
            self.load_files([Path(path)])

    def load_files(self, paths: list[Path]):
        """ドロップ・ファイル選択・コマンドライン引数の共通入口。動画は先頭の 1 件だけ扱う。"""
        if self.converter.is_running:
            return
        videos = [p for p in paths if p.is_file() and p.suffix.lower() in config.VIDEO_EXTENSIONS]
        if not videos:
            QMessageBox.warning(self, "読み込みエラー", "対応している動画ファイルではありません。")
            return
        if len(paths) > 1:
            QMessageBox.information(
                self, "お知らせ",
                f"複数ファイルが指定されたため、先頭の1件を読み込みます。\n{videos[0].name}")
        self.load_video(videos[0])

    def load_video(self, path: Path):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = probe(path, self.ffprobe)
        except Exception as e:  # noqa: BLE001  ffprobe の失敗理由はさまざまなので一括で表示
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "読み込みエラー", f"動画を解析できませんでした。\n\n{e}")
            return
        QApplication.restoreOverrideCursor()

        self.info = info
        self._show_video_info(info)
        self._fill_video_dependent_options(info)

        self.progress.setValue(0)
        self.btn_open_folder.setEnabled(False)
        self.lbl_status.setText("設定を選んで「変換開始」を押してください。")
        self._set_video_loaded(True)
        self.refresh_output_path()
        self.update_estimate()

    def _show_video_info(self, info: VideoInfo):
        self.lbl_name.setText(str(info.path))
        br = f" / {info.video_kbps:,.0f} kbps" if info.video_kbps else ""
        audio = "音声あり" if info.has_audio else "音声なし"
        self.lbl_spec.setText(
            f"{info.width} × {info.height} / {info.fps:.2f} fps / {info.codec}{br} / "
            f"{format_duration(info.duration)} / {audio}")
        self.lbl_size.setText(format_size(info.size_bytes))

    def _fill_video_dependent_options(self, info: VideoInfo):
        """解像度・フレームレートの候補を元動画に合わせて作り直す。"""
        # 作り直しの途中で update_estimate が走らないようシグナルを止める
        for cmb in (self.cmb_res, self.cmb_fps):
            cmb.blockSignals(True)
            cmb.clear()

        self.resolutions = resolution_options(info.width, info.height)
        self.cmb_res.addItems([r.label for r in self.resolutions])
        # 初期値: 元より1段小さい解像度（なければ元のサイズ）
        self.cmb_res.setCurrentIndex(1 if len(self.resolutions) > 1 else 0)

        self.fps_list = fps_options(info.fps)
        self.cmb_fps.addItems([label for label, _ in self.fps_list])

        for cmb in (self.cmb_res, self.cmb_fps):
            cmb.blockSignals(False)

    # ================================================================ 出力先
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
        """出力ファイル名を決め直す（同名ファイルがあれば番号付きになる）。"""
        if not self.info:
            self.txt_output.setText("")
            return
        self.output_path = default_output_path(self.info.path, self.output_dir)
        self.txt_output.setText(str(self.output_path))
        self.txt_output.setToolTip(str(self.output_path))
        self.btn_out_reset.setEnabled(self.output_dir is not None and not self.converter.is_running)

    def open_output_folder(self):
        target = self.last_output
        if target and target.exists():
            # エクスプローラーでファイルを選択状態にして開く（文字列で渡すとシェルを経由しない）
            subprocess.Popen(f'explorer /select,"{target}"')
        elif self.output_path:
            os.startfile(self.output_path.parent)

    # ================================================================ 設定・予想サイズ
    def current_settings(self) -> ConvertSettings:
        return ConvertSettings(
            resolution=self.resolutions[self.cmb_res.currentIndex()],
            bpp=config.QUALITY_PRESETS[self.cmb_quality.currentIndex()].bpp,
            fps=self.fps_list[self.cmb_fps.currentIndex()][1],
            audio_kbps=config.AUDIO_OPTIONS[self.cmb_audio.currentIndex()].kbps,
            codec=config.CODECS[self.cmb_codec.currentIndex()],
        )

    def update_estimate(self):
        if not self.info or self.cmb_res.currentIndex() < 0 or self.cmb_fps.currentIndex() < 0:
            return
        s = self.current_settings()
        est = estimate_size(self.info, s)
        orig = self.info.size_bytes
        ratio = (1 - est / orig) * 100 if orig else 0
        if ratio > 0:
            self.lbl_estimate.setText(f"予想サイズ: 約 {format_size(est)}　（{ratio:.0f}% 削減）")
            self.lbl_estimate.setStyleSheet(f"color: {COLOR_GOOD};")
        else:
            self.lbl_estimate.setText(f"予想サイズ: 約 {format_size(est)}　（削減効果なし）")
            self.lbl_estimate.setStyleSheet(f"color: {COLOR_WARN};")
        v = target_video_kbps(self.info, s)
        a = effective_audio_kbps(self.info, s)
        self.lbl_estimate_note.setText(
            f"映像 {v:,.0f} kbps + 音声 {a:,.0f} kbps で計算（実際の結果は ±10% 程度ずれることがあります）")

    # ================================================================ 変換
    def start_convert(self):
        if not self.info or self.converter.is_running:
            return
        self.refresh_output_path()
        out = self.output_path
        if not out.parent.exists():
            QMessageBox.warning(self, "出力先エラー", "出力先フォルダが存在しません。")
            return
        cmd = build_command(self.ffmpeg, self.info, self.current_settings(), out)

        self.progress.setValue(0)
        self.lbl_status.setText("変換を開始しています...")
        self.btn_open_folder.setEnabled(False)
        self._set_running(True)
        self.converter.start(cmd, out)

    def _on_progress(self, done_sec: float):
        total = self.info.duration
        if total <= 0:
            return
        ratio = min(done_sec / total, 1.0)
        self.progress.setValue(int(ratio * PROGRESS_MAX))
        if ratio > 0.01:  # 序盤は残り時間の推定がぶれるので表示しない
            elapsed = self.converter.elapsed()
            remain = elapsed / ratio - elapsed
            self.lbl_status.setText(
                f"変換中... {format_duration(done_sec)} / {format_duration(total)}　"
                f"経過 {format_duration(elapsed)}・残り約 {format_duration(remain)}")

    def _on_succeeded(self, out: Path):
        self.progress.setValue(PROGRESS_MAX)
        new_size = out.stat().st_size
        orig = self.info.size_bytes
        ratio = (1 - new_size / orig) * 100 if orig else 0
        self.lbl_status.setText(
            f"完了しました（{format_duration(self.converter.elapsed())}）: {format_size(orig)} → "
            f"{format_size(new_size)}（{ratio:.0f}% 削減）\n{out}")
        self.last_output = out
        self.btn_open_folder.setEnabled(True)
        self._after_convert()

    def _on_failed(self, exit_code: int, stderr_tail: list[str]):
        self.progress.setValue(0)
        detail = "\n".join(stderr_tail[-8:])
        if exit_code == -1:
            self.lbl_status.setText("FFmpeg を起動できませんでした。")
            QMessageBox.critical(self, "変換エラー", detail)
        else:
            self.lbl_status.setText("変換に失敗しました。")
            QMessageBox.critical(
                self, "変換エラー", f"変換に失敗しました（終了コード {exit_code}）。\n\n{detail}")
        self._after_convert()

    def _on_cancelled(self):
        self.progress.setValue(0)
        self.lbl_status.setText("キャンセルしました。")
        self._after_convert()

    def _after_convert(self):
        self._set_running(False)
        self.refresh_output_path()  # 次回用に、重複しないファイル名へ更新

    # ================================================================ 状態制御
    def _set_video_loaded(self, loaded: bool):
        """動画の読み込み有無に応じて操作できる部品を切り替える。"""
        for w in (self.cmb_res, self.cmb_quality, self.cmb_fps, self.cmb_codec,
                  self.btn_out_browse, self.btn_start):
            w.setEnabled(loaded)
        self.cmb_audio.setEnabled(loaded and bool(self.info and self.info.has_audio))
        self.btn_out_reset.setEnabled(loaded and self.output_dir is not None)

    def _set_running(self, running: bool):
        """変換中は設定を触れないようにする。"""
        self._set_video_loaded(not running)
        self.drop_area.setEnabled(not running)
        self.btn_cancel.setEnabled(running)

    def closeEvent(self, event):
        if self.converter.is_running:
            ans = QMessageBox.question(self, "確認", "変換中です。中止して終了しますか？")
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            self.converter.abort_blocking()
        event.accept()
