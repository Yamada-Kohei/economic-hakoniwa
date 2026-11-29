# 使っている外部のもの

外部のライブラリや素材を足すときは、同じ変更でこの表も更新してください。
どれもこのプロジェクトの MIT ライセンスと両立するものだけを使います。

## Python のライブラリ（pip で入れるもの。リポジトリには含めません）

| 名前 | 用途 | ライセンス | 出典 |
|---|---|---|---|
| Django | サーバー | BSD-3-Clause | https://www.djangoproject.com/ |
| pywebpush（任意） | 公電の Web Push 通知 | MPL-2.0 | https://github.com/web-push-libs/pywebpush |
| PyYAML | 定義データの読み込み | MIT | https://pyyaml.org/ |
| jsonschema | 定義データの検証 | MIT | https://github.com/python-jsonschema/jsonschema |
| gunicorn（公開サーバー用） | ゲームの本体を動かす | MIT | https://gunicorn.org/ |
| psycopg（任意） | PostgreSQL への接続 | LGPL-3.0 | https://www.psycopg.org/ |
| pytest（開発用） | 自動テスト | MIT | https://pytest.org/ |
| pytest-django（開発用） | 自動テスト | BSD-3-Clause | https://github.com/pytest-dev/pytest-django |
| pytest-xdist（開発用） | 自動テストを同時にいくつも回す | MIT | https://github.com/pytest-dev/pytest-xdist |
| execnet（開発用、pytest-xdist が使う） | 自動テストを同時にいくつも回す | MIT | https://github.com/pytest-dev/execnet |
| Ruff（開発用） | 書式と誤りの検査 | MIT | https://github.com/astral-sh/ruff |

psycopg は LGPL ですが、ライブラリとして import して使うだけで、コードを取り込んだり改変したりはしないため、
このプロジェクトを MIT で公開することとは衝突しません。PostgreSQL を使うときだけ入れます。

pywebpush は任意の外部ライブラリとして import し、ソースは取り込まず改変しません。
ブラウザ通知を送る環境だけ `pip install ".[push]"` で入れます。

## 公開サーバーで使う道具（OS の部品として入れるもの。リポジトリには含めません）

| 名前 | 用途 | ライセンス | 出典 |
|---|---|---|---|
| Caddy | ゲームと HP の静的なファイルを返し、gunicorn へ渡す | Apache-2.0 | https://caddyserver.com/ |
| cloudflared | Cloudflare Tunnel（家から外へつなぐ） | Apache-2.0 | https://github.com/cloudflare/cloudflared |
| PostgreSQL | DB | PostgreSQL License | https://www.postgresql.org/ |

## ブラウザ側

外部のライブラリは使っていません。

## 絵・音などの素材

マップの絵は下の表のとおりです。絵のないものは、色付きのひし形と立方体をコードで描きます。
出典とライセンスが分からない素材は使いません。

マップの絵（`server/static/themes/` の下）を足すときは、下の表に1行ずつ足します（決まりは
[docs/map-art.md](docs/map-art.md)）。パスはファイルか、まとめて同じ条件ならフォルダで書けます。
AI で作った絵は、作った道具の名前と、依頼した人を書きます。自動テストが、表に載っていない絵を見つけます。

| パス | 作った人 | ライセンス | 出典 |
|---|---|---|---|
| server/static/themes/default/sprites | Claude（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/radar@s2.svg・radar@s3.svg・radar@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/air_defense@s2.svg・air_defense@s3.svg・air_defense@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/barracks@s2.svg・barracks@s3.svg・barracks@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/department_store@s2.svg・department_store@s3.svg・department_store@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/school@s2.svg・school@s3.svg・school@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/fortress@s2.svg・fortress@s3.svg・fortress@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/missile_base@s2.svg・missile_base@s3.svg・missile_base@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/police@s2.svg・police@s3.svg・police@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/university@s2.svg・university@s3.svg・university@s4.svg | むぎ（tools/sprites/silhouette.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/img/push/icon-192.png・icon-512.png | OpenAI Codex が既存の官邸の SVG を PNG に変換（新しい絵の制作なし）。依頼: Claude | MIT | このリポジトリの server/static/themes/default/sprites/capital/official_residence-palace.svg |
| server/static/themes/default/sprites/facility/barracks.svg | OpenAI Codex（幾何の形で作成）を Claude が直した（窓・軍艦。tools/sprites/silhouette.py で生成）。依頼: セビーリャ | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/naval_base.svg | OpenAI Codex（幾何の形で作成）を Claude が直した（窓・軍艦。tools/sprites/silhouette.py で生成）。依頼: セビーリャ | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/naval_base@sw.svg | OpenAI Codex（幾何の形で作成）を Claude が直した（窓・軍艦。tools/sprites/silhouette.py で生成）。依頼: セビーリャ | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/naval_base@ne.svg | OpenAI Codex（幾何の形で作成）を Claude が直した（窓・軍艦。tools/sprites/silhouette.py で生成）。依頼: セビーリャ | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/naval_base@nw.svg | OpenAI Codex（幾何の形で作成）を Claude が直した（窓・軍艦。tools/sprites/silhouette.py で生成）。依頼: セビーリャ | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/radar.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/unit/infantry.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/fleet/frigate.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/ship | むぎ（幾何の形で作成。tools/sprites/ship_sprites.py で生成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/trench_back.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/trench_front.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/arms_plant.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/copper_smelter.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/electronics_plant.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/fortress.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/missile_plant.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/missile_base.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/air_defense.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/facility/nuclear_facility.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/unit/armor.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/unit/rebels.svg | OpenAI Codex（赤いベレー帽への変更は Claude。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/fleet/corvette.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/fleet/submarine.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/fleet/transport.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/battlefield.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/occupied.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/ruined.svg | OpenAI Codex（幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |
| server/static/themes/default/sprites/overlay/contaminated.svg | Claude（Anthropic。幾何の形で作成。依頼: セビーリャ） | MIT | このリポジトリ |

## GitHub Actions

| 名前 | ライセンス |
|---|---|
| actions/checkout | MIT |
| actions/setup-python | MIT |
