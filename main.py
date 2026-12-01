"""動画サイズ調整ツール - 起動用スクリプト。

    python main.py [動画ファイル]

実装は video_size_adjuster パッケージにあります（構成は docs/DEVELOPMENT.md）。
"""

import sys

from video_size_adjuster.app import main

if __name__ == "__main__":
    sys.exit(main())
