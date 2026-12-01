# 開発者向けドキュメント

改修・機能追加をする人向けに、コードの構成と仕組みをまとめています。
使い方は [README.md](../README.md) を参照してください。

## 全体像

このツールは「ffprobe で動画を調べる → 設定からビットレートを決める → ffmpeg を実行する」という流れの薄い GUI ラッパーです。
動画処理そのものはすべて FFmpeg が行い、Python 側は **設定値の計算** と **コマンドの組み立て**、**進捗の表示** だけを担当します。

```mermaid
flowchart LR
    A[動画ファイル] -->|probe.py<br/>ffprobe| B[VideoInfo]
    B -->|resolution.py| C[解像度・fps の候補]
    C -->|画面で選択| D[ConvertSettings]
    D -->|estimate.py| E[予想サイズ表示]
    D -->|ffmpeg.py| F[ffmpeg コマンド]
    F -->|gui/converter.py<br/>QProcess| G[出力 MP4]
```

## ディレクトリ構成

```text
main.py                       起動用スクリプト（video_size_adjuster.app.main を呼ぶだけ）
run.bat                       pythonw で main.py を起動（コンソール窓なし）
video_size_adjuster/
  app.py                      起動処理: QApplication 作成、FFmpeg 検出、引数のファイルを読み込み
  config.py                   プリセットと定数 ★挙動を変えたいときはまずここ
  models.py                   データクラス: VideoInfo / Resolution / ConvertSettings
  probe.py                    ffprobe の JSON 出力 → VideoInfo（回転メタデータも考慮）
  resolution.py               縦横比を保った解像度候補、fps 候補の生成
  estimate.py                 目標ビットレートと予想サイズの計算
  ffmpeg.py                   ffmpeg/ffprobe の検出、変換コマンドの組み立て
  formatting.py               サイズ・時間の表示整形、出力ファイル名の決定
  gui/
    main_window.py            メインウィンドウ（表示と各モジュールの呼び出しのみ）
    converter.py              ffmpeg プロセスの実行・進捗解析・キャンセル・途中ファイル削除
    drop_area.py              ドラッグ＆ドロップ受付エリア
tests/
  test_core.py                gui 以外のロジックのテスト
```

### 依存の向き

```text
gui/  ──▶  ffmpeg.py, estimate.py, resolution.py, probe.py, formatting.py  ──▶  models.py  ──▶  config.py
```

- `gui/` 以外は **PySide6 に依存しません**。CLI 化やバッチ処理に流用する場合も、そのまま import できます。
- `gui/main_window.py` には計算ロジックを書かず、ロジック側の関数を呼ぶだけにしています。

## 主な仕組み

### 解像度候補の作り方（resolution.py）

H.264 / H.265 は幅・高さが偶数である必要があります。縦横比を **厳密に** 保つため、次の手順で候補を作ります。

1. 幅と高さの最大公約数 `g` で割って最小の整数比 `rw:rh` を求める（1920×1080 → 16:9）。
2. `rw × m` / `rh × m` が両方偶数になる倍率 `m` だけを使う（`rw`・`rh` のどちらかが奇数なら `m` は偶数に限定）。
3. `config.STANDARD_SHORT_SIDES`（1080, 720, …）ごとに、短辺がその値以下で最大になる `m` を探す。
   - 短辺がちょうど一致すれば `720p`、少し小さければ `720p相当` と表示。
4. 厳密に一致するサイズが見つからない比率（1366×768 = 683:384 など）は、比率の誤差が `ASPECT_TOLERANCE`（0.5%）以内の近似サイズを `720p≈` として出す。
5. 候補が 3 件未満なら 75% / 50% / 25% で補う。

### 予想サイズの計算

`estimate.py` の計算式です。

```text
映像ビットレート[kbps] = 画質(bpp) × コーデック係数 × 幅 × 高さ × fps / 1000
                         ※ ただし元動画の映像ビットレートを上限、50 kbps を下限とする
音声ビットレート[kbps] = 選んだ値（元の音声ビットレートを上限）／音声なしなら 0
予想サイズ[byte]       = (映像 + 音声) × 1000 / 8 × 再生秒数 × 1.01（MP4 コンテナ分）
```

- **bpp**（bits per pixel per frame）は「1 画素・1 フレームあたり何ビット使うか」で、画質プリセットの正体です。
- **コーデック係数** は H.264 を 1.0 としたときの必要ビットレート比です（H.265 は 0.6）。
- ffmpeg には同じ映像ビットレートを `-b:v` で指定する（平均ビットレート指定）ため、予想と結果がほぼ一致します。

### ffmpeg コマンド（ffmpeg.py）

1920×1080 → 1280×720、H.264、音声 128 kbps の場合、次のようなコマンドになります。

```text
ffmpeg -hide_banner -nostdin -y -i in.mov -map 0:v:0
  -vf scale=1280:720:flags=lanczos
  -c:v libx264 -preset medium -b:v 2211k -maxrate 3316k -bufsize 4422k -pix_fmt yuv420p
  -map 0:a:0 -c:a aac -b:a 128k
  -map_metadata 0 -movflags +faststart -progress pipe:1 -nostats out.mp4
```

| オプション | 理由 |
| --- | --- |
| `-map 0:v:0` / `-map 0:a:0` | 最初の映像・音声トラックだけを使う（字幕や副音声は出力しない） |
| `-maxrate` / `-bufsize` | 激しい場面で瞬間的にビットレートが跳ね上がりすぎないようにする |
| `-pix_fmt yuv420p` | 10bit や 4:4:4 の元動画でも、ほとんどのプレーヤーで再生できる形式にそろえる |
| `-movflags +faststart` | Web やチャットでダウンロード完了前から再生できるようにする |
| `-progress pipe:1` | 進捗を標準出力に `out_time_us=...` 形式で出させる |

### 進捗とキャンセル（gui/converter.py）

- `QProcess` で ffmpeg を非同期実行し、標準出力の `out_time_us` を読んで `progress` シグナルを出します。
  画面側は「処理済み秒数 ÷ 動画の長さ」で進捗率と残り時間を出しています。
- エラー表示用に stderr の末尾 15 行だけを保持します。
- キャンセル・失敗時は途中まで書かれた出力ファイルを削除します。終了直後は Windows がファイルをロックしていることがあるため、0.3 秒間隔で最大 10 回再試行します。
- 変換中にウィンドウを閉じた場合は `abort_blocking()` で同期的に停止・削除します（終了処理中はタイマーが動かないため）。

## よくある改修

### 画質プリセットを追加・調整したい

`config.py` の `QUALITY_PRESETS` に追加するだけです。画面の選択肢と予想サイズの計算に自動で反映されます。

```python
QUALITY_PRESETS = [
    QualityPreset("最高画質", 0.18),   # 追加
    QualityPreset("高画質", 0.12),
    ...
]
DEFAULT_QUALITY_INDEX = 2              # 先頭に追加したら初期選択のインデックスもずらす
```

### コーデックを追加したい（例: AV1）

`config.py` の `CODECS` に追加します。`bitrate_factor` は H.264 比の目安です。

```python
Codec("AV1（最高圧縮・低速）", "libsvtav1", 0.5, ["-preset", "8"]),
```

使う FFmpeg のビルドにエンコーダーが含まれているか `ffmpeg -encoders | findstr av1` で確認してください。
出力コンテナは MP4 固定なので、MP4 に入らないコーデックは追加できません。

### 解像度・フレームレートの候補を変えたい

`config.py` の `STANDARD_SHORT_SIDES`（短辺のピクセル数）と `STANDARD_FPS` を編集します。

### 出力ファイル名を変えたい

`config.py` の `OUTPUT_SUFFIX`、または `formatting.py` の `default_output_path()` を編集します。

## テスト

```powershell
python -m unittest discover -s tests -v
```

- 標準ライブラリの `unittest` だけで動きます（追加インストール不要、FFmpeg も不要）。
- 対象は `gui/` 以外のロジック（解像度候補、予想サイズ、コマンド生成、表示整形など）です。
- 画面と実際の変換は手動で確認してください。確認の観点:
  - ドラッグ＆ドロップ／クリックでの読み込み
  - 設定変更で予想サイズが変わる
  - 変換完了後に予想サイズと実サイズが近い
  - キャンセルで途中ファイルが消える
  - 変換中にウィンドウを閉じると確認が出て、途中ファイルが消える

## リリース時の手順

1. `python -m unittest discover -s tests` が通ることを確認する
2. `video_size_adjuster/__init__.py` の `__version__` を上げる（番号の付け方は [CHANGELOG.md](CHANGELOG.md) の冒頭を参照）
3. [CHANGELOG.md](CHANGELOG.md) の「未リリース」に書いた内容を、新しいバージョンの見出しの下へ移す

日々の変更では、コミットのたびに CHANGELOG.md の「未リリース」に 1 行追記しておくと、リリース時にまとめる手間が省けます。

## AI で改修するときのヒント

このツールは Claude Code で作成しています。AI に改修を頼む場合は、このドキュメントと `config.py` を先に読ませると、
「プリセットの追加は config.py」「計算は gui に書かない」といった方針に沿った変更になりやすくなります。
変更後は `python -m unittest discover -s tests` が通ることを確認し、[CHANGELOG.md](CHANGELOG.md) にも追記させてください。
