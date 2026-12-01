"""ffmpeg プロセスの実行管理。

画面（main_window）からは「start / cancel を呼ぶ」「シグナルを受け取る」だけで済むよう、
QProcess の扱い・進捗の解析・失敗時やキャンセル時の途中ファイル削除をここにまとめている。
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

STDERR_TAIL_LINES = 15      # エラー表示用に保持する ffmpeg の stderr の行数
DELETE_RETRY_COUNT = 10     # 途中ファイル削除の再試行回数
DELETE_RETRY_INTERVAL = 0.3  # 秒


class Converter(QObject):
    """ffmpeg を 1 本ずつ実行する。

    Signals:
        progress(done_sec): エンコード済みの再生位置（秒）。
        succeeded(output_path)
        failed(exit_code, stderr_tail): exit_code が -1 なら ffmpeg を起動できなかった。
        cancelled()
    """

    progress = Signal(float)
    succeeded = Signal(object)  # Path
    failed = Signal(int, list)
    cancelled = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._process: QProcess | None = None
        self._output: Path | None = None
        self._stdout_buf = ""
        self._stderr_tail: list[str] = []
        self._cancel_requested = False
        self.started_at = 0.0   # time.monotonic() の値

    @property
    def is_running(self) -> bool:
        return self._process is not None

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at

    # ---------------------------------------------------------------- 操作
    def start(self, cmd: list[str], output: Path):
        """cmd（ffmpeg.build_command の戻り値）を実行する。output は失敗時の削除対象。"""
        if self.is_running:
            raise RuntimeError("変換はすでに実行中です。")
        self._output = output
        self._stdout_buf = ""
        self._stderr_tail = []
        self._cancel_requested = False
        self.started_at = time.monotonic()

        p = QProcess(self)
        p.readyReadStandardOutput.connect(self._on_stdout)
        p.readyReadStandardError.connect(self._on_stderr)
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(self._on_error)
        self._process = p
        p.start(cmd[0], cmd[1:])

    def cancel(self):
        """変換を中止する。完了すると cancelled シグナルが出る。"""
        if not self.is_running:
            return
        self._cancel_requested = True
        self._process.kill()

    def abort_blocking(self, timeout_ms: int = 3000):
        """アプリ終了時用。プロセスを止め、途中ファイルを同期的に削除する。

        終了処理中はイベントループ（タイマー）が動かないため、cancel() と違い待機して削除する。
        """
        if not self.is_running:
            return
        self._cancel_requested = True
        self._process.kill()
        self._process.waitForFinished(timeout_ms)
        for _ in range(DELETE_RETRY_COUNT):
            try:
                if self._output and self._output.exists():
                    self._output.unlink()
                break
            except OSError:
                time.sleep(DELETE_RETRY_INTERVAL)

    # ---------------------------------------------------------------- QProcess のイベント
    def _on_stdout(self):
        # -progress pipe:1 の出力は「key=value」の行の繰り返し。行の途中で届くことがあるのでバッファする
        self._stdout_buf += bytes(self._process.readAllStandardOutput()).decode("utf-8", "replace")
        *lines, self._stdout_buf = self._stdout_buf.split("\n")
        for line in lines:
            key, _, value = line.strip().partition("=")
            # out_time_ms は歴史的経緯で実際はマイクロ秒（out_time_us と同じ値）
            if key in ("out_time_us", "out_time_ms") and value.isdigit():
                self.progress.emit(int(value) / 1_000_000)

    def _on_stderr(self):
        text = bytes(self._process.readAllStandardError()).decode("utf-8", "replace")
        self._stderr_tail = (self._stderr_tail + text.splitlines())[-STDERR_TAIL_LINES:]

    def _on_error(self, error: QProcess.ProcessError):
        # 起動失敗のときは finished が来ないので、ここで終了扱いにする
        if error == QProcess.FailedToStart:
            self._finish()
            self.failed.emit(-1, ["FFmpeg を起動できませんでした。"])

    def _on_finished(self, exit_code: int, _status):
        out = self._output
        if self._cancel_requested:
            self._finish()
            _remove_later(out)
            self.cancelled.emit()
        elif exit_code == 0 and out and out.exists():
            self._finish()
            self.succeeded.emit(out)
        else:
            tail = list(self._stderr_tail)
            self._finish()
            _remove_later(out)
            self.failed.emit(exit_code, tail)

    def _finish(self):
        if self._process is not None:
            self._process.deleteLater()
        self._process = None


def _remove_later(path: Path | None, retries: int = DELETE_RETRY_COUNT):
    """途中まで書かれた出力を削除する。終了直後はファイルロックが残ることがあるので再試行する。"""
    if not path or not path.exists():
        return
    try:
        path.unlink()
    except OSError:
        if retries > 0:
            QTimer.singleShot(int(DELETE_RETRY_INTERVAL * 1000),
                              lambda: _remove_later(path, retries - 1))
