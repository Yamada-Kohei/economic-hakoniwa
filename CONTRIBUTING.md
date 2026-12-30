# 開発に参加する

改造や修正を歓迎します。小さな変更でも PR を出してください。

## 手元で動かす

README の「動かし方」のとおりです。変更したら次の2つが通ることを確かめてください。

```sh
ruff check . && ruff format --check .
pytest
```

PostgreSQL でも確かめるときは `DATABASE_URL=postgres://... pytest`。
`pytest -n auto` で、試験を頭の数だけ同時に回せます（pytest-xdist。CI はこの形で4つ同時に回します）。

## CI で回る試験

CI（`.github/workflows/ci.yml`）は、変えたファイルに要る試験だけを回します。

| 変えたファイル | 回るもの |
|---|---|
| `docs/` だけ | 文書の確かめ（`tools/spec/design_index.py check` と docs/ を読む試験） |
| `tools/deploy/`・`tools/nightly/`・`tools/perf/`・`tools/regime_cmp/`、上の階の説明（README など） | 上に加えて lint（ruff・shellcheck・公開サーバーの台本の試験・定義データ・移行ファイルの作り忘れ） |
| `server/`・`tests/server/`・`manage.py`、画面の道具（`tools/playtest/` など） | 上に加えて画面の試験（`tests/server` と `tests/core/test_dates.py`）。`server/static/js/` なら JavaScript の試験も |
| それ以外（`hakoniwa_core/`・`packs/`・`schemas/`・`game.yaml`・`pyproject.toml`・`tests/core/`・CI 自身など） | すべての試験 |

- PR では、本番と同じ PostgreSQL・Python 3.12 で回します。同じ PR に続けて push すると、前の回は取り消します。
- 試験のファイルは 6 つの組に分け、組ごとに別の機械で同時に回します（`tools/ci/test_part.py`）。どのファイルも、ちょうど 1 つの組に入ります。試験を足すときに、組を書き足す所はありません。
- main への push では、LAN の世界と同じ SQLite・Python 3.12 で回します。範囲は、前に main の CI が通った commit からの差で決めます（通らなかった変更は次の push でもう一度試します）。核を変えたときは 50 島 × 30 ターンの試し回しも回します。
- 手動（Actions の「Run workflow」）では、SQLite・PostgreSQL × Python 3.12・3.13 の 4 通りで、すべてを回します。
- release への PR（本番へ出す PR）は、main への push の CI が通っていることと起動の最小確認だけを見ます。

## コードの決まり

- **コアの中で Django を import しない。** `hakoniwa_core/` は Django もデータベースも知りません。
  自動テスト（`tests/core/test_boundaries.py`）がこの依存を検査します。
- **コード中に数値を直接書かない。** ゲームの数値は定義データ（`packs/`）かサーバー設定（`game.yaml`）に置きます。
- **関数には型の注釈（type hints）を付ける。** 読む人の助けにするためで、型検査の道具は必須にしません。
- **名前は英語、説明は日本語。** コードの名前とコミットメッセージは英語、画面の文字列・説明書・コメントは日本語で書きます。
- **定義データは文字列の名前で参照する。** 施設の種類などを DB の外部キーにしません。
- **量は整数で持つ。** 財の量は 1000 分の 1 単位、お金は通貨の最小単位の整数です。丸めは `hakoniwa_core/units.py` だけで行います。
- **DB 固有の書き方をしない。** Django の ORM（どうしても要るときは標準の SQL だけ）を使い、SQLite でも PostgreSQL でも動くようにします。
- **島の処理順に結果が左右されないようにする。** 島ごとの段は自分の島だけを書き換え、乱数は `ctx.rng(island.id)` から取ります。
  詳しくは [docs/modules.md](docs/modules.md)。
- **AI の入り口も人と同じにそろえる。** 命令・画面・画面に出す値・地図の重ね表示を足したり変えたりしたら、同じ PR で
  JSON API と MCP の道具（`server/web/mcp.py`）と国の要約・差分（`server/web/overview.py`）も合わせます。
  AI が人と同じことをできるようにするためで、合わせ漏れは `tests/server/test_ai_parity.py` が見つけます
  （[docs/architecture.md](docs/architecture.md) の「AI 用の入り口」）。

## 経済の決まりを足すとき

ゲームの経済はつながっているので、1 つの決まりがほかの所の崩れ（連鎖倒産・飢饉・ターンの停止）を起こしやすいです。
次の順で入れます（設計書のタブ 12 GT-44）。

1. 新しい決まりは `game.yaml` の設定で切れるように作り、既定は「切」（今の動きのまま）で main に入れます。
2. 決まりの試験は、設定の値を試験の中で入れて場面を組み立てます（例 `tests/core/test_clothing_clearance.py` の `monkeypatch.setitem(game.config.get("market"), "clearance_ratio", 2)`）。
   既定を切り替えても落ちないようにするためです。何十ターンも回した世界の結果に頼る試験にはしません（GT-35）。
3. 既定を「入」にする PR は別に出し、同じコードで「切」と「入」を `measure compare` で比べた崩れの表を本文に貼ります。
   崩れが増えたら既定にしません。1 つの PR で既定を変える決まりは 1 つにします。

## 外部のものを足すとき

外部のライブラリや素材（絵・音・フォント）を足すときは、同じ変更で [THIRD_PARTY.md](THIRD_PARTY.md) に
出典とライセンスを書いてください。MIT と両立しないもの、出典やライセンスが分からないものは使えません。
他のゲームのコードや素材を写すこともしません。

## マップの絵

島の俯瞰図の絵の決まり（名前・大きさ・基準点・形式・確かめ方）は [docs/map-art.md](docs/map-art.md) にあります。
絵がないものは色の箱で描くので、1枚ずつ足せます。AI エージェント向けの説明は [AGENTS.md](AGENTS.md) です。

## PR

- 1つの PR では1つのことをします。
- 定義データの形（`schemas/`）を変えるときは、`docs/defs.md` も一緒に直します。
- 段を足す・並べ替えるときは、`docs/modules.md` の段の表も一緒に直します（`tests/core/test_docs_match.py` が
  `game.yaml` の `stages:` と比べます）。
- `game.yaml` に既定が切（`名前: false`）の切り替えを足すときは、`docs/plan/default-off-switches.md` の表 A に
  1 行（何をするか・W・測りの結果）足します（`tests/core/test_default_off_switches.py` が見張ります）。
- 設定や定義データの数字を変えたら、`python tools/spec/settings.py diff origin/main` の出力を PR の本文に
  貼ります。今の数字の一覧は `python tools/spec/settings.py markdown` で読み物の形にできます。
- DB のモデルを変えたら `python manage.py makemigrations` で移行ファイルを作って含めます。
- 遊ぶ人に見える変更（画面・命令・ゲームの決まり）をしたら、コミットの文に `更新履歴: 〜しました。` の行を
  1つ書きます。反映（migrate）のとき、トップの画面の「更新履歴」にコミットの日付で写ります（`server/web/top.py`）。
  載った文は管理画面の「更新履歴」で直す・隠すができ、コードを変えないお知らせもそこで足せます。
  既定が切の切り替えを足すコミットには書かず、既定を入にするコミットに書きます（遊ぶ人に見えるのはそのときから）。
  本番へ出す（main → release）前に、`git log --no-merges origin/release..origin/main` で遊ぶ人に見える物に
  この行があるかを確かめます。抜けていたら、文を本人に見せてから `server/web/top.yaml` の updates に
  本番に入った日付で足します（11-16〜11-24 に抜けが出たため）。
  中の直し・試験・道具だけの変更には書きません。そのときは行そのものを書かず、理由を書きたいときは
  「更新履歴」の語を使わずに本文へ書きます（「更新履歴: 〜のため足さない」のようなメモは、そのまま
  本番のお知らせに出てしまいます）。文は遊ぶ人の言葉で書き、PR・コミット・試験・関数の名前は入れません。
  文は 200 字までです（お知らせに写すとき 200 字で切れます）。
  PR では CI がこの行を確かめ、禁止語（足さない・足しません・PR・コミット・試験・テスト）が
  入っているか、文が 200 字を超えていたら落ちます（`python tools/spec/check_changelog.py origin/main..HEAD` で手元でも確かめられます）。
