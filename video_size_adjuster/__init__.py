"""動画サイズ調整ツール。

パッケージ構成（詳細は docs/DEVELOPMENT.md）:

- config      … 画質・コーデック・音声などのプリセットと定数（挙動を調整したいときはここ）
- models      … データクラス（VideoInfo / Resolution / ConvertSettings）
- probe       … ffprobe で動画情報を読み取る
- resolution  … 解像度・フレームレートの選択肢を作る
- estimate    … 目標ビットレートと予想ファイルサイズを計算する
- ffmpeg      … ffmpeg の場所を探し、変換コマンドを組み立てる
- formatting  … サイズ・時間の表示整形、出力ファイル名の決定
- gui/        … PySide6 の画面（ロジックは上記モジュールに委譲）

gui 以外のモジュールは PySide6 に依存しないため、単体でテスト・再利用できます。
"""

__version__ = "1.1.0"  # 変更したら docs/CHANGELOG.md も更新する
