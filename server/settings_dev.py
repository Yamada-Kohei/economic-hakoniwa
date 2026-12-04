"""試験（pytest）用の設定。server/settings.py と同じで、DJANGO_DEBUG の既定だけ 1（開発モード）。

server/settings.py は DJANGO_DEBUG の既定が 0（本番の動き）で、そのままだと DJANGO_SECRET_KEY を
求める。試験は開発モードで回すので、設定を読む前に既定を 1 にする。環境変数で先に決めてあれば
そちらを使う（`DJANGO_DEBUG=0 pytest` なら本番の動きで回る）。
pyproject.toml の DJANGO_SETTINGS_MODULE がこれを指す。公開サーバー・LAN・測りは使わない。
"""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")

from server.settings import *  # noqa: E402, F403
