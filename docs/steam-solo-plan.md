# ST-2 Steam 向け一人用版の技術調査

2026-12-03。調査時の版は `cfb661aa`。台帳 ST-2 の対象は、1 人が 1 島を運営し、残りの島を NPC が回す「箱庭経済国家」の Steam 版。日本の販売価格は台帳の決定どおり 1,980 円を前提にする。 [制作台帳](plan/ledger.md)

**初版の試作案は Windows x64、専用ウィンドウ内の既存 Django 画面、SQLite、`autoplan` の標準設定、合計 30 島（人間 1・NPC 29）。** プレイヤーの操作で 1 ターンずつ進め、同じ PC に保存する。50 島（人間 1・NPC 49）は大規模設定の候補にする。公開サーバーの設置、外部 AI への接続、プレイヤーによる Python や DB の導入を省ける構成である。

一人用の表示方式は 2026-12-03 20:38 JST の決定（掲示板 #8101）に従い、ローカルの Django を起動して、既存の画面を専用ウィンドウで表示する。

## 1. NPC に流用できる範囲と難易度

| 現行の入口 | NPC ができること | 初版で扱う範囲 |
| --- | --- | --- |
| `plan_turn` | 前ターンの実績を見て食料・電力・資材・産業の建設、教育、財政、飢えへの対処などの命令を選ぶ | 経済を運営する相手の基礎にする。工事順の弱点や計画経済の運用差も引き継ぐ |
| `plan_trade` | 貿易が始まった島で公開貿易圏を一つ作り、未加盟の島が加盟を出す。商社の輸出入は通常の経済処理で動く | 圏の設立と加盟まで。二国間の契約交渉や同盟には別の判断が要る |
| `plan_war` | 宣戦された場合や内戦の兆候に、停戦・講和への署名、兵舎・国防費・徴募・歩兵編成で対応する | 受け身の防衛まで。能動的な開戦や核施設建設には別の判断が要る |

`plan` と `open` は共に 50 島を標準の計画で運営する測定用の場面。`open` は移民の受け入れを全島で開く命令も並べる。`war` の攻め手は `warscene` が組む。これらは経済や性能の比較の材料にする。 [autoplan.py](../hakoniwa_core/autoplan.py) · [measure.py](../hakoniwa_core/measure.py) · [warscene.py](../hakoniwa_core/warscene.py)

ソロ用の入口では、セーブに持つ NPC の島 ID だけを命令の発行先にする。人間の島も市場・貿易・外交の計算に参加する。公開貿易圏の設立候補と保留中の設立命令の確認を NPC に絞り、最大人口の島が人間でも NPC が圏を作れるようにする。人間の加盟はプレイヤーの操作で行う。NPC も既存の命令検査・行政力・議会・必要資源の判定を通す。繰り越し命令があるターンの重複発行も確認する。 [autoplan.py](../hakoniwa_core/autoplan.py) · [命令の実行](../hakoniwa_core/modules/planning/__init__.py)

難易度は島ごとの判断設定で作る。まず標準を現行のまま基準にし、食料・発電の余裕、品薄への反応、予算見直し頻度、教育や国防の優先度を候補にする。既存の見習い・標準・堅実・老練の案では、例えば食料の余裕を 1.0／1.1／1.2／1.3 倍、予算見直しを 8／6／5／4 ターンごとにする。値は試験候補。資金・資源・生産式・行政力は全島に同じルールを適用する。島ごとの設定と版は建国時に決めてセーブに記録する。 [NPC の段の先行案（未マージ、`08b853af`）](https://github.com/Yamada-Kohei/economic-hakoniwa/blob/08b853af/docs/plan/steam-npc-tiers.md) · [現行の設定値](../hakoniwa_core/autoplan.py)

同じ種で標準と各段を比べ、混在する世界でも飢え・品切れ・財政・輸出入と生き残る取引相手の数を見る。工事枠を増やすと資材の取り合いが強まる。単独の GDP 順位で段を決めず、30 島でも商人の供給が薄れる時期に貿易が続くことを確認する。 [制作台帳 ST-5・ST-25](plan/ledger.md)

## 2. 1 台の PC でのターン時間

X870（Ryzen 9 9950X3D）の保存済みログを使用した。`seconds ÷ turns` は世界生成、NPC の命令作り、コア計算、測定用の集計・時系列出力の経過時間の平均。対応する `.log` の「最大」はコア処理の最大で、NPC の命令作りは計測区間の外にある。いずれも DB なし、全島 NPC、再開なし。ジョブ数は別々の世界を同時に計算した本数である。 [simulate.py](../hakoniwa_core/simulate.py) · [measure.py](../hakoniwa_core/measure.py)

| X870 の記録（版・同時ジョブ数） | 場面 | 島 | 種 | ターン | JSON `seconds` | 秒／ターン | コア最大 |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 11-23 `cmp-x870/quick`（`620b0707`・10） | `plan` | 50 | 1、2 | 300 | 1,211.31–1,214.14 | 4.04–4.05 | 5.35 秒 |
| 同上 | `open` | 50 | 1 | 300 | 1,364.67 | 4.55 | 5.73 秒 |
| 11-24 `main-edea54d6-full/out`（`edea54d6`・16） | `plan` | 50 | 1–4 | 500 | 2,787.27–2,851.02 | 5.57–5.70 | 7.19 秒 |
| 同上 | `open` | 50 | 1、2 | 500 | 3,204.26–3,231.34 | 6.41–6.46 | 8.15 秒 |

原票はプロジェクトの `runs/<表の記録>/plan-s<種>-t<ターン>.json` と `open-s<種>-t<ターン>.json`、同名の `.log`。50 島でコア平均と経過時間平均の差は約 0.25–0.34 秒／ターン。ここには計測の仕事も入るため、NPC の時間は試作時に独立して採る。別機種の参考として、`measure.py` のバッチ順序用の値は、HAL の旧版 `c2d2639` で `plan` 7.9 秒、`open` 8.5 秒／ターン。 [バッチの所要時間の目安](../hakoniwa_core/measure.py)

| ソロ設定の候補 | 現時点の見立て | 判断 |
| --- | --- | --- |
| 30 島 | 50 島の上記平均に `30 ÷ 50` を掛けると `plan` 約 2.4–3.4 秒、`open` 約 2.7–3.9 秒。島数に比例すると置いた、計測処理込み・DB なしの概算 | 初版の標準候補。貿易・移民・施設数・国債の増え方で比例から外れうる。30 島は直接計測が要る |
| 50 島 | X870 の既存計測で平均約 4.0–6.5 秒。コアだけで 8.15 秒かかったターンもある | 高性能 PC の大規模設定候補。後半や低速 PC では、DB の読み書きと表示を足して 10 秒を超える可能性がある |

目標案は「ターンを進める」を押してから、保存が確定し画面が更新されるまで、中央値 5 秒以内・95 パーセンタイル 10 秒以内。30 島と 50 島を同じ版・同じ種で比べ、想定する下限 PC でも、序盤、300・500 ターン前後、長期の 1,000 ターン以降の区間で計測する。区間ごとの中央値・95 パーセンタイル・最大と、NPC・コア・DB の読み込み／書き込み／コミット・画面待ちの内訳を採る。50 島を提供する判断は、この結果と 30 島での貿易の成立を見てから行う。 [長期に重くなる理由と旧計測](scale.md)

コア側の再計測は `simulate` の島数指定で行える。以下は 30 島・種 1 の例。同じ条件で島数と場面を振り、`--out` の `seconds` と標準出力を採る。DB 側の切り分けには、別の試験用 SQLite に作ったサンプル世界で `profile_turn --keep --autoplan` を使える。表示の「合計」の外に `autoplan` とコミットがあり、前回の約定を引き継がない試験用経路なので、最終判定は配布候補での操作計測で行う。今回の新規実行はローカル Python へのアクセス拒否で進まず、表は保存済み実測から算出した。 [profile_turn.py](../server/turns/management/commands/profile_turn.py)

```powershell
New-Item -ItemType Directory -Path runs/st2-perf -Force | Out-Null
python -m hakoniwa_core.simulate --scenario plan --islands 30 --seed 1 --turns 300 --out runs/st2-perf/plan-30-s1-t300.json
```

SQLiteの合成測定で、各島につき更新1件と台帳追記1件を一括保存した。各100回の保存時間のp95は、50島で0.59 ms、100島で0.76 ms、300島で1.07 msだった（掲示板 #8029）。この数値は保存区間の参考値で、配布候補によるターン全体の計測は試作時に行う。

## 3. ローカルに残す Django と DB

| 部分 | ソロ版での扱い |
| --- | --- |
| `hakoniwa_core`、定義パック | 経済計算、命令の判定、生成ルールを共用する。ソロ専用の入口で人間の命令と NPC の命令をそろえて渡す |
| Django、ORM、HTML／JS／Canvas | 既存の画面、JSON API、モデルとマイグレーションを利用。初回にローカルのプレイヤーを作り、セッション・所有権・CSRF は使う |
| SQLite | 現行の既定バックエンドを採用し、プレイヤー領域に 1 セーブ枠あたり 1 DB を置く。PostgreSQL 用の設定と依存は公開運用側で使う |
| 公開運用 | 公開登録、共有掲示板、外部 MCP・AI 鍵、Web Push・管理者メールはソロ設定で無効化する。定期 `run_turn`、Caddy・Cloudflare Tunnel・systemd は配布構成から外す。ゲーム内の条約・貿易・通知表示はローカルで使えるようにする |

Django を使うことで、画面に必要な API、命令キュー、所有権とセーブの移行を共用できる。コアだけで動かす場合、これらの入出力を作り直す作業も発生する。初版はソロ用の設定とルートを足し、ゲームが利用する Django アプリを共用する。 [構成](architecture.md)

Windows の WSGI サーバー候補は Waitress。`127.0.0.1` のみに待ち受け、`DEBUG=0`、インストールごとの秘密鍵、厳密なホスト検査とローカルセッションを使う。既存設定の版付き `/static/v-…/` は現在 Caddy で処理するため、ローカルの静的配信にも対応させる。バイナリとセーブの場所を分け、二重起動は既存セッションへ案内する。専用ウィンドウはローカルサーバーの起動を確認してから画面を開く。終了時は書き込みの完了を待ち、起動した側が子プロセスを停止する。 [settings.py](../server/settings.py) · [Waitress](https://docs.pylonsproject.org/projects/waitress/en/stable/)

**ターン確定。** 「次のターン」は対象ターン番号付きの POST とし、命令編集・NPC 生成・計算・書き込みを同じセーブ枠で直列化する。確定済みの番号への再送は同じ結果を返す。SQLite では `select_for_update()` に行ロックの効果がなく、既存の `run_turn(force=True)` は更新中判定も飛ばす。ソロ入口で単一書き込みを保証し、通常の DB 主キーを持つ NPC 命令行を同じトランザクションで作る。測定用 `queue_orders` の島内の仮 ID を `WorldRepository.save` の主キー更新に渡すと、他の命令行と衝突しうる。処理中も画面は応答し、失敗時は直前の確定ターンから再試行できる形にする。 [ターン処理](../server/turns/services.py) · [WorldRepository](../server/world/repository.py) · [Django の SQLite 注記](https://docs.djangoproject.com/en/5.2/ref/databases/#queryset-select-for-update-not-supported)

**保存と読み込み（ST-3／H-7）。** セーブに世界・命令キュー・NPC 設定と版・定義の版を持ち、直前の `stats`・`markets`・`trades` を復元してから NPC に判断させる。現行の `WorldRepository.load` にはその 3 種の復元を足す必要がある。測定用スナップショットには #524 で 3 種の持ち運びが入った。製品のセーブと長期の一致は別途確認する。手動保存や退避のコピーは確定ターンで SQLite のバックアップ API を使い、更新時のマイグレーション前にも退避を作る。同じ種・同じプレイヤーの命令で、1,200 ターン通して遊んだ場合と 500 ターンで終了して再開した場合の世界、次の NPC 命令、帳簿、履歴が一致することを出荷条件にする。 [simulate.py](../hakoniwa_core/simulate.py) · [再開の回帰試験](../tests/core/test_measure_resume.py) · [制作台帳 ST-3](plan/ledger.md) · [SQLite Backup API](https://www.sqlite.org/backup.html)

## 4. Steam への配布方法と同梱ライセンス

Windows x64 の第一候補は **Tauri＋WebView2 の専用ウィンドウと PyInstaller `onedir` の Django バックエンド**。Steam のゲームフォルダーにウィンドウ用 EXE とバックエンド一式を置く。ランチャーはインストール先を基準にバックエンドの EXE を起動する。`onedir` の EXE と付随ファイルはディレクトリ構造ごと収録する。ウィンドウ側で起動失敗を表示でき、Python の凍結ビルドとウィンドウのビルドを独立して切り分けられる。配布工程では Rust と Python の両方をビルドする。

| ウィンドウの候補 | 同梱方法と容量への影響 | 版とライセンスの確認 |
| --- | --- | --- |
| **Tauri＋WebView2** | Tauri のランチャーと Python の配布物を同梱する。PC に既設の Evergreen を使う構成では WebView2 本体の depot 増分は 0 B | Tauri・Rust の依存・WebView2 Loader のライセンスを収集する。WebView2 のインストーラーや Fixed Version を載せる場合は Microsoft の再配布条件も確認する |
| **pywebview＋WebView2** | Python 側にウィンドウを持たせる候補。Edge Chromium を使う前提で、`onedir` に pywebview と Windows 用の依存を収録する。既設の Evergreen を使う場合の容量条件は Tauri と同じ | pywebview・pythonnet など実際に入る依存の告知と .NET の動作要件を確認する。WebView2 の再配布条件は Tauri 案と共通 |
| **Electron** | Chromium と Node.js の実行環境をウィンドウと一緒に載せる。WebView2 の有無に依存しない構成にでき、depot にブラウザー実行環境の容量が加わる | Electron と Chromium などの第三者ライセンス表示を収録し、配布する Electron の更新を管理する |

`onedir` は起動ごとの一時展開がなく配布ファイルを点検しやすい。凍結時にデータや依存の収録が難しい場合は、同じウィンドウに CPython embeddable ZIP とビルド時に用意した依存を組み合わせる。どの案でも、テンプレート、静的ファイル、翻訳 `.mo`、フォント、`game.yaml`、`packs`、`schemas`、マイグレーション、SQLite などの実行に必要な DLL を収録物として検査する。 [PyInstaller の配布形態](https://pyinstaller.org/en/stable/operating-mode.html) · [PyInstaller のデータ指定](https://pyinstaller.org/en/stable/spec-files.html) · [埋め込み用 CPython](https://docs.python.org/3.12/using/windows.html#the-embeddable-package) · [Tauri の外部バイナリ](https://v2.tauri.app/develop/sidecar/) · [pywebview](https://github.com/r0x0r/pywebview) · [Electron](https://github.com/electron/electron)

**配布容量。** 現行の `server/`、`hakoniwa_core/`、`packs/`、`schemas/`、`game.yaml` は計 9.92 MiB（10,397,258 B）。作業コピーのファイルを `Get-ChildItem -File -Recurse` で取得し、`__pycache__` と `.pyc`・`.sqlite3`・`.sqlite`・`.db` を除いて `Measure-Object Length -Sum` で集計した参考値。試作で共通部分（Python・依存・ゲームデータ・フォント）と各ウィンドウの追加分、導入用ランタイムの有無を揃えて、depot のダウンロード容量とインストール後の容量を測る。

**初回起動。** Evergreen 既設の場合と未導入の場合を分けて、Steam から導入後にネットを切った初回起動まで確認する。未導入 PC もオフラインで初回起動の対象にする場合は、公式 Evergreen Standalone Installer を含める案を先に評価する。Fixed Version を選ぶ場合は配布物にランタイムを加え、ゲームの更新で WebView2 も更新する。 [WebView2 の配布](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)

SteamPipe では Windows の depot と起動 EXE を設定する。Steamworks SDK はアップロードに使い、ゲーム本体への API 組み込みは任意。提出時には配布用パッケージと検証用パッケージの depot をそろえ、素の Windows に Steam から入れて「プレイ」から起動・新規作成・保存・終了を確認する。初回インストール後のオフライン起動も別に確認する。初版はローカル保存で、Steam Cloud を付ける場合は確定済みのセーブだけを同期対象にする。 [SteamPipe](https://partner.steamgames.com/doc/sdk/uploading) · [SDK](https://partner.steamgames.com/doc/sdk) · [審査](https://partner.steamgames.com/doc/store/review_process) · [Steam Cloud](https://partner.steamgames.com/doc/features/cloud)

| 任意依存 | ソロ版の選択 | 同梱する場合の確認点 |
| --- | --- | --- |
| `psycopg[binary]`（LGPL-3.0） | `[postgres]` ごと除外し SQLite を使用 | 結合物に LGPL §4 が適用される場合、利用の告知、GPL・LGPL 本文、改変のデバッグ用の逆解析、互換ライブラリへの差し替えまたは再結合の手段を確認する。`[binary]` 由来の `libpq` なども対象。 [psycopg のライセンス](https://github.com/psycopg/psycopg/blob/master/LICENSE.txt#L604) · [バイナリの構成](https://www.psycopg.org/psycopg3/docs/basic/install.html#binary-installation) |
| `pywebpush`（MPL-2.0） | `[push]` ごと除外しゲーム内表示を使用 | 実行形式で配る場合は MPL §§3.1–3.4 に沿って、同梱した版の対象ファイルとその改変のソースの入手方法を案内し、ライセンス表示を保持する。別ファイルのゲーム本体には MIT を適用できる。 [pywebpush のライセンス](https://github.com/web-push-libs/pywebpush/blob/main/LICENSE) · [MPL 本文](https://www.mozilla.org/en-US/MPL/2.0/#distribution-of-executable-form) |

PyInstaller の商用配布例外は採用できる。各同梱物の条件は個別に満たす。両 extra を省いたクリーンな環境でビルドし、EXE 内と depot の双方で対象パッケージ・推移依存・DLL の収録を点検する。Python、Django、PyYAML、jsonschema、配布サーバー、フォントや素材を出荷した版で台帳化し、著作権・ライセンス本文を同梱する。ゲーム本体の MIT 本文も用意する。Steam の契約・EULA と折り合うかの確認は実ビルドの構成を基に ST-1 で行う。Content Survey では、ルールで命令を選ぶ NPC の仕様に加え、出荷物の絵や翻訳での AI 使用も実態に沿って確認する。 [pyproject.toml](../pyproject.toml) · [THIRD_PARTY.md](../THIRD_PARTY.md) · [PyInstaller のライセンス](https://pyinstaller.org/en/stable/license.html) · [Content Survey](https://partner.steamgames.com/doc/gettingstarted/contentsurvey)

## 5. 試作から出荷判断まで

1. **30 島の試作。** 専用ウィンドウに出した既存の画面で建国し、標準 NPC と 1 ターン進め、終了して同じセーブに戻る。最大人口が人間の場面でも NPC の圏ができ、人間と NPC の命令がそれぞれの島で処理されることを確認する。
2. **保存と計測。** H-7 の長期比較に加え、二重押し、保存中の強制終了、旧版セーブの更新を試す。配布候補で 30 島・50 島を測り、下限スペック、標準設定、大規模設定を決める。30 島で取引相手が不足する場合は、初期の島の構成を見直す。
3. **NPC の幅を決める。** 標準と難易度候補を同じ種と混在世界で比べ、ゲームとして差が出る値を選ぶ。能動的な外交や戦争を初版の売りにする場合は、NPC に必要な判断を別途設計する。
4. **Steam の出荷物を確認する。** クリーンな Windows で起動、各言語の画面、ネット切断後の再開、アップデート後の保存互換を確認する。ST-1 の表示・権利確認と Steam の審査チェックリストを、実際に配るビルドで通す。
