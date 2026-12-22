# 1 全体とターンの流れ

ゲームの骨格です。部品の分け方、世界と島の作り、暦、1 回のターン更新で起きること、25 の段の役目、島の順番に結果が左右されない決まり、量を整数で持つ決まり、定義データとパック、命令の扱い、保存と巻き戻しを扱います。各段の中身は仕組みごとのタブに、実装の細部（Django のアプリ・DB の表・API・段の表・命令の一覧）は `docs/architecture.md`・`docs/modules.md`・`docs/defs.md`・`docs/packs.md` にあります。

## コードの場所と試験

- 段の進め方: `hakoniwa_core/turn/engine.py`（段を `stages` の順に呼ぶ、島ごとの段と全島の段）、`hakoniwa_core/turn/context.py` の `StageContext`、`hakoniwa_core/turn/rng.py`（乱数の作り方）、`hakoniwa_core/registry.py`（段・命令・式の差し替え口）
- ターンの実行と保存: `server/turns/services.py` の `run_turn`（更新中の印・写し・トランザクション）と、`update_is_stale`・`order_write_blocked`（残った印の判定と、命令の書き換えの可否）。入り口の JSON の読み方: `server/jsonbody.py`
- お金の帳簿: `hakoniwa_core/ledger.py` の `post`・`pay`。量の単位: `hakoniwa_core/units.py`
- 定義データ: `hakoniwa_core/defs/`（`loader.py` の `load_defs`、`defs.py` の `Defs`）、`packs/`。命令: `hakoniwa_core/orders.py`
- 試験: tests/core/test_engine.py、tests/core/test_defs.py、tests/core/test_rules.py、tests/server/test_turns.py
- 細部: `docs/architecture.md`・`docs/modules.md`・`docs/defs.md`・`docs/packs.md`

## つながり

- 前提にしていること: 定義データの検証、サーバーの定期実行、お金がすべて帳簿を通ること、各段が自分の島だけを書き換えること。
- 前提にされていること: すべての段（タブ 2〜10）、画面と統計（タブ 11）、確かめ方（タブ 12）、全島の段の形（タブ 9）。
- 詳しくは下の「前提と依存」。

## 決まりの一覧

| 番号 | 決まり（一行） | 状態 | 設定の名前 | 試験 |
| --- | --- | --- | --- | --- |
| OV-01 | ルールは純粋な Python のコア `hakoniwa_core` に置き、Django は保存・アカウント・画面だけを受け持つ。依存はブラウザ → Django → コア → 定義データの一方向で、コアは Django も DB も import しない | 決定 | | tests/core/test_boundaries.py |
| OV-02 | 世界は 1 サーバーに 1 つ。島は `island.size` 四方の中に描き、世界マップの区画は島数の `world.cells_per_island` 倍。距離は区画の距離 | 決定 | `island.size`, `island.land_min`, `island.land_max`, `world.cells_per_island`, `world.default_islands` | tests/server/test_turns.py::test_sample_world_has_full_islands, tests/core/test_founding.py |
| OV-03 | 1 ターンは箱庭暦の 1 か月。ターン 1 が `calendar.first_year` 年の 1 月で、12 の倍数のターンが年の終わり。年の長さは `dates.TURNS_PER_YEAR` の 1 か所だけに書く | 決定 | `calendar.name`, `calendar.first_year` | tests/core/test_dates.py, tests/server/test_calendar.py |
| OV-04 | 定期実行が `run_turn` を呼び、次の更新時刻（間隔は `turn.interval_minutes`）になっていなければ何もしない。一時停止中も進めない | 決定 | `turn.interval_minutes` | tests/server/test_turns.py::test_run_turn_advances_once_per_interval, ::test_paused_world_does_not_advance |
| OV-05 | 更新中の印を立て、世界全体を読み込んで写し（バックアップ）を取ってから段を回す。印の後に届いた命令は次のターンに回る | 決定 | `backups.keep` | tests/server/test_turns.py::test_orders_arriving_during_update_wait_for_next_turn, ::test_backups_are_pruned |
| OV-06 | 進行役は `stages` に並べた順に段を呼ぶだけ。段はモジュールが登録し、入れ外しと並びは `game.yaml` で決める。設定にある段がどのモジュールにもなければ起動しない | 決定 | `stages` | tests/core/test_engine.py::test_unknown_stage_in_config, ::test_pack_module_adds_stage, tests/core/test_docs_match.py |
| OV-07 | 読み込みから書き戻しまでは 1 つのトランザクション。途中で失敗したら何も書かず、ターンを進めず、管理者にメールする | 決定 | | tests/server/test_turns.py::test_failed_turn_writes_nothing |
| OV-08 | 島ごとの段は `run_island` の中でその島だけを書き換え、他の島は段が始まる前の写しだけを読む | 決定 | | tests/core/test_engine.py::test_other_island_requires_flag, ::test_island_order_does_not_matter |
| OV-09 | 全島の段は「集める `collect` → 一度に決める `resolve` → 各島に返す `apply`」の 3 つに分け、島は番号の順で決める | 決定 | | tests/core/test_engine.py, tests/core/test_phase3_3.py::test_island_order_does_not_change_the_bond_stage |
| OV-10 | 乱数は世界の種・ターン番号・段の名前・島の番号から作る。同じ種なら、処理の順番や島の数が変わっても同じ結果が出る | 決定 | | tests/core/test_engine.py::test_random_stages_are_deterministic, ::test_island_rng_does_not_depend_on_island_count, tests/core/test_gate.py::test_same_seed_same_result |
| OV-11 | 同じものを取り合うときは定義データの優先順位と番号で順を決め、それでも並ぶときだけ乱数を使う | 決定 | | tests/core/test_rules.py::test_allocation, ::test_employment_by_priority_and_commute |
| OV-12 | 量は整数で持つ。お金は通貨の最小単位、財は `units.QUANTITY_SCALE` 分の 1、率は `units.BASIS` 分の 1。丸め（切り捨て）は `units.py` の関数だけで行う | 決定 | | （未確認） |
| OV-13 | お金は `ledger` の `post`・`pay` を通してだけ動く。記録の段が毎ターン帳簿を確かめ、合わなければそのターンを失敗にする | 決定 | | tests/core/test_economy.py::test_ledger_catches_balance_changed_without_entry, ::test_ledger_catches_negative_deposit |
| OV-14 | 島をまたぐお金と運ぶ途中の荷は、全島の段 `trade_check` が毎ターン突き合わせ、合わなければ止める | 決定 | | tests/core/test_trade.py, tests/core/test_phase3_3.py::test_world_check_finds_swap_mismatch |
| OV-15 | 定義データはすべてパック。本体パック → 必要とされたパック → 名前順に読み、JSON Schema とファイルをまたぐ確認で検証し、読み込んだ `Defs` は変更できない | 決定 | `packs`, `packs_dirs`, `schemas_dir` | tests/core/test_defs.py |
| OV-16 | 同じ名前の定義はエラー。上書きは `override: true` を明示して数値だけ差し替える | 決定 | | tests/core/test_defs.py::test_name_collision_is_error, ::test_override_changes_numbers_only |
| OV-17 | 定義データは文字列の名前で参照し、DB の外部キーにしない。世界は読み込んだパックの版を持ち、移し替えがないまま定義が消えたら更新を止める | 決定 | | tests/server/test_turns.py::test_removed_definition_stops_update |
| OV-18 | 式は名前の付いた差し替え口で、`formulas` で別の関数に替えられる。モジュール固有の状態は島・マス・世界の `ext` に入れる | 決定 | `formulas` | tests/core/test_engine.py::test_formula_override |
| OV-19 | コード中に数値を直接書かず、定義データか `game.yaml` に置く。関門の目安と標準の計画の数はルールではないので例外 | 決定 | | （未確認） |
| OV-20 | 命令は受付時と実行時の 2 回検証する。行政力の範囲で上から実行し、足りなくなった所で止めて残りは次のターンに回す。失敗は理由をターンログに書き、命令を失敗にする（外交・部隊・貿易の命令は後の世界の段が断ることがあり、そのときも命令を実行済みから失敗に直す） | 決定 | `orders.base_admin_power`, `orders.max_admin_power` | tests/core/test_rules.py::test_orders_run_in_turn, ::test_admin_power_limits_orders, ::test_admin_power_from_civil_servants |
| OV-21 | 画面用の別の計算を持たず、施設の収支や統計はターン更新で保存した記録から作る。記録を残す期間は設定で決める | 決定 | `records.journal_turns`, `records.trades_turns`, `records.books_turns`, `records.history_turns` | （未確認） |
| OV-22 | DB 固有の書き方をせず Django の ORM だけを使い、SQLite と PostgreSQL のどちらでも動かす。自動テストは両方で回す | 決定 | | tests/server/test_settings.py |
| OV-23 | 巻き戻しは世界全体を同じ時点にそろえる。後に建国した島は建国時の姿に戻し、実行した命令は待ちに戻し、書く前に帳簿と島をまたぐお金・荷を確かめる | 決定 | `backups.keep` | tests/server/test_turns.py::test_rollback_restores_state |
| OV-24 | 前のフェーズから続く島は、更新の初めの段 `upgrade` が 1 度だけ移し替える | 決定 | | tests/core/test_shocks.py::test_upgrade_from_phase2_1_keeps_production, tests/core/test_phase3_2.py::test_upgrade_gives_old_islands_a_climate_and_blends_it_in |
| OV-25 | 財の量の単位（トン・m³・台・MWh など）は定義データに持ち、画面では「資源」と呼ぶ。ゲームの 1 トンは実物よりかなり大きいまま | 仮 | （設定にない） | （未確認） |
| OV-26 | ベータ版は家に置く専用の機械 1 台で動かし（10-25 に VPS から変更）、世界を複数動かすときは DB とサービスを世界ごとに分ける。写しはゲームの中と、毎晩の DB（機械の中の HDD に 30 日分）の 2 重（10-26 に家の外の写しをやめた） | 決定 | `backups.keep` | （未確認） |
| OV-28 | 更新が走っている間は、命令の列の書き換えを受け付けない（409。更新が読んだ列と食い違わせない）。PostgreSQL では島ごとに命令専用の行に鎖をかけるので、別の島の書き換えは並行して進められる。更新は先に受け付けた書き換えが終わってから命令を読み込む。強制終了などで印だけが残ったときは、次の呼び出しが印を外して更新をやり直し、管理者にメールする。残った印の判定には、PostgreSQL では世界の行の鎖と印を立てた直後の短い猶予、SQLite では印の古さを使う | 決定 | `HAKONIWA_UPDATE_STALE_MINUTES`（環境変数） | tests/server/test_turns.py::test_leftover_updating_mark_is_cleared_after_the_stale_limit, ::test_orders_are_refused_while_an_update_is_running, ::test_row_lock_tells_a_running_update_from_a_leftover_mark, ::test_orders_saved_while_waiting_for_the_queue_lock_run_this_turn, ::test_order_writes_on_different_islands_can_overlap |
| OV-29 | JSON を受ける入り口は、壊れた本文・オブジェクトでない本文・NaN や Infinity・項目の型違い・ありえない値を送られても 500 にせず、400 台で断る。3.0 のように小数の形で書いた整数は、同じ数なので 3 と読む（`server/jsonbody.py`）。命令の整数の欄（番号・座標・額など）は整数の形で書いた数だけを通し、数の大きさは 10 の 15 乗まで（値段の欄は 10 の 12 乗、最低賃金は 10 の 8 乗、量の欄は 10 の 9 乗、固定相場のレートは 10 の 6 乗まで。`orders.yaml` の `maximum`）にする。NaN と無限大は数の欄に入れない。形は受け付けるときと実行するときの両方で見て、実行のときに合わなければその命令が失敗になる（`hakoniwa_core/orders.py` の `PayloadValidator`・`MAX_NUMBER`） | 決定 | | tests/server/test_bad_input.py、tests/core/test_orders.py::test_integer_fields_take_only_numbers_written_as_integers, ::test_numbers_have_a_size_limit, ::test_every_field_has_a_type_and_prices_and_quantities_have_lower_limits, ::test_every_kind_checks_its_numbers_when_queued_and_when_run |
| OV-27 | 登録は誰でもできる。守りは同じ接続元から登録できる数、パスワードの試しすぎの上限、管理画面での非表示 | 決定 | `accounts.signups_per_ip`, `accounts.remember_days` | tests/server/test_web.py |
| OV-30 | 前もって並べておける命令の数（命令の列の上限）は、次のターンの行政力（画面に出す値）の `orders.queue_months` か月分で、少なくとも `orders.base_queue` 件。1 ターンに実行できる数（行政力）は変えず、使い残しもためない（2026-11-13 本人「何もしなかったら溜まるのはおかしい」）。行政力が下がって列が上限を超えても並べてある命令は消さず、上限を下回るまで新しく足せないだけ（丸ごとの置き換えは今の列の数までなら通り、並べ替えと消すはいつでもできる）。受付は島の命令の鎖を取った後に、行政力と上限を取り直してもう一度見る（確かめの間に待ちが減ったりターンが進んで行政力が下がったりしても、上限を超えて列を増やさない）。上限は持ち主の命令の列の答え（JSON API・MCP の `report page=orders`・`set_orders`・`add_order`・`remove_order`）と国の要約の `orders.max_queue` に出し、命令のページに 1 行で添える（Steam 版は、左下の命令の列を開いた所の説明に同じ文で添え、長い列は命令の行だけを中で送る）。MCP の `summary` は、答えが大きい国では命令の列を頭の `orders.base_queue` 件と残りの数 `orders.pending_more` だけにする（長い列だけで、AI のアプリに途中で切られない大きさを超えないように）。列の全部は `report page=orders` で読み、`set_orders` で置き換える前に全部を読むように道具の説明に書く（頭だけを送り直すと残りが消えるため）。足せないときの文には上限・行政力・月数・最低の件数を書く。手引き（詳しい仕組みの「前もって並べる」と入門）も同じ決まりで書く。前は行政力によらず同じ数で、行政力の高い国ほど早く列が尽きた（W-350。公開世界の掲示板 t/25 #56、t/36 の Q.2010） | 決定 | `orders.base_queue`, `orders.queue_months`, `orders.base_admin_power`, `orders.max_admin_power` | tests/server/test_order_queue.py::test_queue_limit_follows_admin_power, ::test_queue_over_the_limit_keeps_orders_and_refuses_more, ::test_replace_rechecks_queue_limit_after_lock, ::test_add_and_replace_recheck_admin_power_after_lock, ::test_new_country_queue_limit_is_the_base, tests/server/test_help_start.py::test_guides_say_orders_go_one_or_two_at_a_time_and_queue_only_for_absence, tests/server/test_mcp_summary_size.py::test_long_order_queue_keeps_its_head_and_tells_where_to_read_the_rest |
| OV-31 | 1 回に作るお金と、物価の指数と、物価に合わせて決める値段には、大きさの限りを置く。中央銀行が 1 ターンに作る自国通貨は、外国の通貨を買う払い（介入 FX-37・固定相場 FX-38・受け身の買い FX-30。1 つの通貨ごと）、次のターンの支払いの見込みで自動で出す国債の発行（FS-12）、融通で作って貸す分（FX-81。借りる国と段を全部合わせて）のそれぞれで、10 の 15 乗まで。物価の指数（UI-08）は、前のターンの指数に掛けて続くので、建国のときの 10 の 12 乗倍から 10 の 12 乗分の 1 まで。初めの値段に物価を掛けて決める値段（海外の商人の売り値と買い値 FX-59、新しい財の値段 MK-30）は、1 単位 10 の 12 乗まで。限りの大きさは、命令に書ける数（OV-29）にそろえた。ゲームの釣り合いの数ではなく、ありえない大きさの数を計算と記録に入れないための数なので、設定でなく `hakoniwa_core/units.py`（`MAX_NUMBER`・`MAX_PRICE`）に置く。ふつうの大きさの国の計算は変わらない | 決定 | | tests/core/test_money_limits.py::test_money_made_to_buy_a_currency_has_a_limit, ::test_no_empty_buy_order_when_one_unit_costs_more_than_the_limit, ::test_usual_lending_by_the_issuer_follows_the_gdp, ::test_currency_lent_by_its_issuer_has_a_limit, ::test_bonds_issued_for_the_next_turn_have_a_limit, ::test_price_index_has_a_limit, ::test_prices_that_follow_the_index_have_a_limit |

### 仮の決まり

| 番号 | 何の代わりか | いつ外すか |
| --- | --- | --- |
| OV-25 | 量の単位を実物に近づけること（1 人あたりの消費・施設の産出・値段をまとめて合わせ直す。今は表示の単位を変えるだけで足りる見込み） | バランス調整の最後（タブ 14） |

## 仕組み

### 設計書の骨格

企画書の決定事項に従います。用語は企画書と同じく「マス」「施設」「政治体制」「経済体制」を使い、コードの名前は英語で `facility` のように添えます。設計書には数字を書かず設定の名前で指し、決まったことは「13 決定の台帳」と仕組みのタブの本文の 2 か所に書きます（読み方と方針はタブ 0）。数字や決まりで迷ったら、コードと `game.yaml` が正です。

### 部品の分け方

4 つの層に分けます。定義データ（`packs/`・`schemas/`・`game.yaml`）、コア（`hakoniwa_core/`。定義の読み込みと検証、世界の状態、ターン処理、各モジュール、乱数、一括シミュレーション）、Django サーバー（`server/`。保存、アカウント、命令の受付、ターン更新の実行、掲示板と公電、管理画面、JSON API）、ブラウザ（画面と俯瞰図のマップ）です。矢印は使う側から使われる側への一方向で、ルール本体は画面からでもテストからでも同じように呼ばれます。これで、ルールだけを pytest や一括シミュレーションで動かせ、改造する人も画面を立ち上げずに試せます。

使うライブラリは最小限（Django・PyYAML・jsonschema、開発用に pytest と Ruff）で、どれも MIT と両立します。ブラウザ側はビルド作業のない素の JavaScript です。取り込んだものは `THIRD_PARTY.md` に出典とライセンスを書きます。Django のアプリの分け方、コアのファイルの並び、DB の表、API の一覧は `docs/architecture.md` にあります。

### 世界と島

世界は 1 サーバーに 1 つで、ターン番号・乱数の種・読み込んだパックの版を持ちます。島は `island.size` 四方のマスの中に描き、陸地のマス数は `island.land_min` から `island.land_max` の間です（離れ小島も合わせた数）。世界マップは 1 区画に 1 島の区画を、島数（規模の目安は `world.default_islands`）の `world.cells_per_island` 倍だけ並べ、島どうしの距離は区画の距離です。島の持ち主は 1 アカウントで、1 つのアカウントで持てる島は 1 つです。建国の流れと初期値はタブ 2、休止中の島の扱いは下の境目の表にあります。一括シミュレーションとサンプルの島が鉱業資源を選ぶ重みは `world.sample_resources` で、プレイヤーの建国には効きません。

### 暦と時間

ゲームの中の時間は箱庭暦で、1 ターンが 1 か月です。ターン 1 が `calendar.first_year` 年の 1 月で、ターンが 12 の倍数のときが 12 月（年の終わり）、年に 1 度の処理（政情の年の処理、経験の薄れなど）はそのターンに動きます（`dates.is_year_end`）。「1 年のターン数」は `dates.TURNS_PER_YEAR` だけに書き、年率の利子・年の予算・直近 1 年の統計はすべてここから読みます。ターン 0 は暦の始まる前です。季節は入れず、年度は 1 月始まりです。画面は「箱庭暦N年M月（ターン T）」のように日付を主にしてターンを添えます（タブ 11）。国ごとの数え方（世界の暦のまま・建国から数える年・元号）は `Calendar` の `start_turn` を変えて作れる形にしてあり、入れるのはフェーズ4 の初めです（タブ 14）。

現実の時間では、更新の間隔は `turn.interval_minutes` です。ベータ版もこの間隔で進めます（台帳 2026-10-18 のカード。1 日に朝と晩に見れば足りる速さ）。

### 1 回のターン更新で起きること

1. 定期実行が `manage.py run_turn` を呼ぶ。次の更新時刻になっていなければ何もしないので、短い間隔で呼んでも二重に進まない。更新中や一時停止中も進まない。
2. 更新中の印を立てる（残っていた古い印は外してやり直す）。その後に届いた命令は次のターンに回り、更新中は命令の列を書き換えられない。
3. DB から世界全体をコアの状態 `WorldState` に読み込み、写しをバックアップに取る。読み込んだ定義データが DB にあるものを覆っているかを確かめ、消えたものがあれば止める。
4. `stages` の順に段を実行する。島ごとの段は島ごとに、全島の段は世界全体に 1 度。前のフェーズから続く島があれば、初めの段 `upgrade` がその回の最初のターンに 1 度だけ移し替える。
5. 変わったものだけを書き戻し、ターンログと統計、お金の勘定と帳簿の記録を足し、ターン番号を進める。

3〜5 は 1 つのトランザクションです。途中で例外が出たら何も書かず、ターンも進めず、管理者にメールします。帳簿の確かめと世界の確かめが合わないときも例外なので、同じく何も書きません。ターンの途中で世界の状態を取り出して使わないこと（中途半端なため）。一括シミュレーション（`hakoniwa_core.simulate`）は DB なしで同じ段を回します（タブ 12）。

### 段の並びと役目

1 ターンは 25 の段です。段の表（モジュール名・詳しい中身）は `docs/modules.md` にあり、並びは `game.yaml` の `stages` と同じであることを試験が確かめます。ここでは役目を一文ずつ書きます。全島の段は `trade`・`bonds`・`migration`・`rankings`・`trade_check` の 5 つで、ほかは島ごとの段です。

- `upgrade`: 前のフェーズから続く島の移し替え（1 度だけ）。
- `execute_orders`: 命令を上から実行する。税率・予算などの政策もここで変わる（タブ 6）。
- `budget`: 国庫のお金を支出の項目ごとに支払いの順番で取り置く（タブ 6）。
- `employment`: 賃金の高い施設から、通勤圏の労働者と技術者を割り当てる（タブ 4）。
- `production`: 送電網ごとに電力を板寄せして電気代を払い、労働者・投入財・電力の足りた割合で生産する（タブ 5・8）。
- `construction`: 資材と人手のそろった工事を進め、終わった施設を動かし始める。インフラの工事と維持も（タブ 5・8）。
- `payroll`: 賃金・所得税・失業手当を払い、施設ごとの賃金を見直す（タブ 4）。
- `market`: 財ごとの板寄せ、代金・運賃・消費税の支払い、傷んだ物を捨てる、希望価格と操業目標の見直し。計画経済は公定価格で配る（タブ 3・10）。
- `trade`（全島）: 荷下ろし、貿易圏と契約と援助の命令、為替の板寄せ、圏の市場、契約の履行、船出（タブ 9）。
- `banking`: 銀行間と中央銀行への返済、融資の利払いと返済、預金の利子、運転資金の融資、預金の乗り換え（タブ 7）。
- `bonds`（全島）: 国債の利払いと償還、入札と売れ残りの引き受け、売買の市場。外国の持ち手も加わる（タブ 7）。
- `accounts`: 決算。損益・減価償却・補助金・法人税・配当と納付・中央銀行の納付（タブ 5・7）。
- `central_bank`: 政策金利（独立のとき）、銀行間の貸し借り、中央銀行の貸し出し（タブ 7）。
- `failures`: 返済の遅れが続いた施設の倒産と差し押さえ、銀行の破綻と破綻処理（タブ 5・7）。
- `entry_exit`: 民営工場・民間銀行・商社の参入と撤退、差し押さえた施設の売却（タブ 5）。
- `population`: 食べる、増える・減る、幸福度、島を出て行く人（タブ 2）。
- `housing`: 働き口の近くに町を作り、人が増えた町を育てる（タブ 2）。
- `migration`（全島）: 国をまたぐ移民・帰る人・仕送り（タブ 2・10）。
- `politics`: 政情・支持率・選挙・デモと暴動・混乱期間・首都の建物の建て替え（タブ 10）。
- `infrastructure`: インフラの整備度を傷みの分だけ下げ、統計を残す（タブ 8）。
- `education`: 教育水準の入れ替えと、大学の技術者の育成・引退（タブ 8）。
- `events`: まれな災害で施設をしばらく止める。
- `records`: 統計を残し、最後に帳簿を確かめる（合わなければ止める）（タブ 11）。
- `rankings`（全島）: 各産業の建国の後に積んだ経験が世界で 1 位の国の称号と、産業ごとの順位（タブ 11。比べる量はタブ 5 FM-81）。
- `trade_check`（全島）: 島をまたぐお金と運ぶ途中の荷の突き合わせ（タブ 9）。

賃金を市場より先に払うのは、家計がそのターンの賃金で食料を買えるようにするためです。輸出する物はそのターンの島の市場で買って同じターンの貿易の段で圏に出し、輸入した物は届いたターンの貿易の段で下ろして次のターンの島の市場で売ります。

### 島の順番に結果が左右されない決まり

- 島ごとの段（`IslandStage`）は `run_island(island, ctx)` の中でその島の状態だけを書き換えます。他の島を読むときは `reads_other_islands = True` にして `ctx.other_island(id)` を使い、返ってくるのは「この段が始まる前の写し」です。このため、後から島ごとの計算を同時に進めても結果は変わらないはずです（確かめてはいません。タブ 14）。
- 全島の段（`WorldStage`）は `collect` → `resolve` → `apply` の 3 つに分けて書きます。島は番号の順、圏・契約・運ぶ途中の荷は番号の順、圏の市場の約定は近い島の組から割り当てます。島をまたぐお金は `trade/money.py` の `transfer` を通してだけ動かします。
- 乱数は必ず `ctx.rng(island.id)`（全島の段では `ctx.rng()`）から取ります。世界の種・ターン・段の名前・島の番号から作るので、同じ入力から必ず同じ結果が出ます。グローバルな乱数は使いません。
- 同じものを取り合うとき（働き手、配分、同じマスへの攻撃）は、定義データの優先順位と番号で順を決め、それでも並ぶときだけ乱数を使います。板寄せの注文は、施設は番号の順、家計は層の順に出し、同じ値段の注文は優先順位と出した順で配ります。
- 同じ種なら同じ結果になり、島の並び順や保存と読み込みで結果が変わらないことを、試験が確かめます（タブ 12）。

### 量と丸め、お金の帳簿

量は整数で持ちます。お金は通貨の最小単位の整数、財の量は `units.QUANTITY_SCALE` 分の 1 単位の整数（定義データには小数で書ける）、率と金利は `units.BASIS` 分の 1 の整数で、値段は財 1 単位あたりのお金です。端数の丸め（切り捨て）は `units.py` の関数（`round_money`・`money_of`・`part`・`scale_price` など）だけで行い、仕訳の貸し方と借り方が必ず一致するようにします。為替のレートも整数で持ち、小数は `units.BASIS` で桁をずらします（タブ 9）。

お金は `ledger.py` の `post`・`pay`（とそれを包む `economy/funds.py`）を通してだけ動かし、勘定を直接書き換えません。記録の段が毎ターン帳簿の確かめ（貸し借りの一致、お金の総量 = 生まれた額 − 消えた額、など）を行い、崩れたらそのターンを失敗にします。島をまたぐお金と荷は `trade_check` の段が確かめます。帳簿の中身はタブ 7、世界の確かめの中身はタブ 9 にあります。

### 定義データとパック

「ルールはデータ、仕組みはモジュール」を 3 つの入口で実現します。数値や施設を足すなら YAML だけ、計算の式を変えるなら関数を差し替え、新しい仕組みは段と命令を持つモジュールを足します。

- 定義データはすべてパックとして読み込み、標準の資源や施設も本体パック `packs/base/` として書きます。本体と追加パックが同じ仕組みで動くので、追加パックだけが壊れることがありません。ファイルの種類と書き方は `docs/defs.md`、追加パックの作り方は `docs/packs.md` にあります。
- 表示名は `locale/ja/` の同じ名前のファイルに分け、定義ファイルには英語の名前だけを書きます。表示名のない定義は誤りです。
- 検証: 各ファイルの形は JSON Schema（`schemas/`）で確かめ、「レシピに書いた財が存在するか」のようなファイルをまたぐ確認をコードで行います。サーバーの起動時、`manage.py check_defs`、自動テストの 3 か所で走り、誤りはファイル名と行で示します。読み込んだ定義は変更できない `Defs` にまとめ、コアは必ずここから読みます。
- 読み込む順は本体パック → 必要とされたパック → 名前順で、どのパックを使うかは `packs` で決めます。同じ名前の定義はエラーにし、上書きしたいときは `override: true` を明示して数値だけを差し替えます。
- 版と移し替え: 世界には読み込んだパックの版を保存し、版が変わったときはパックに同梱した移し替えの手順を更新前に実行します。移し替えがないまま定義が消える場合は起動を止めます。

### モジュールと式の差し替え

モジュールは `hakoniwa_core/modules/<名前>/`（パックのものは `packs/<パック>/modules/`）に置き、`register(registry)` で次を登録します。段（ターン処理のどこに入るか。並びと入れ外しは `stages`）、命令（種類ごとの処理関数。中身の形と要る行政力は `orders.yaml`）、式（「稼働率」「賃金の見直し」のように名前の付いた差し替え口。`formulas` で別の関数を指定できる）、保存するデータ（モジュール固有の状態は島・マス・世界の `ext` に入れ、表が要る大きいモジュールだけ Django のアプリを対にして持つ）です。式の一覧と書き方の例は `docs/modules.md` にあります。

### 命令の扱い

プレイヤーはいつでも命令を並べられ、並べておける数は次のターンの行政力の `orders.queue_months` か月分（少なくとも `orders.base_queue` 件）までです（下の「並べておける数」）。受付時にコアで中身を検証し、形の誤りはその場で画面に返します。実行時にもう一度検証し（資材が足りない、マスが埋まったなど）、失敗した命令は理由をターンログに書き、命令の結果を失敗にします。外交・部隊・貿易の命令は、命令の段では世界の段への申し送り（`hakoniwa_core/orders.py` の `defer`）を積むだけで、断るかどうかは後の段が決めます。後の段で断られたときは、積んだ命令の番号をたどって命令を実行済みから失敗に直し（`fail_deferred`）、理由を付けます。行政力は 1 ターンに実行できる命令の数で、中央省庁で働く公務員の数で増え、最低 `orders.base_admin_power`・最大 `orders.max_admin_power` です。命令ごとの消費は `orders.yaml` の `admin_cost` で、名前の変更は消費しません。足りなくなった所で止め、残りは次のターンに回します。議会の要る命令は実行の前に命令の関門（`add_order_gate`）で採決します（タブ 10）。ほかの国に見せるかどうか（`orders.yaml` の `secret`）はタブ 11、行政力の中身はタブ 6 にあります。

並べておける数（OV-30）: 命令の列は、何日か見に来られない人がその間の分を前もって入れておくための物です。1 ターンに実行できる数は行政力の分だけで、使い残しは持ち越しません（行政力をためると、何もしない国ほど後でまとめて動けることになり、現実の役所の決裁の速さと合わない）。その代わり、並べておける予定の数を行政力に合わせ、行政力の `orders.queue_months` か月分にします。行政力の高い国ほど 1 ターンに多く実行するので、同じ数のままだと早く列が尽きます。月数でそろえると、どの国も同じ期間の予定を並べておけます（現実の政府も、予算と事業の予定は 1 年の単位で組みます）。行政力の低い国は月数分が少なくなりすぎるので、少なくとも `orders.base_queue` 件は並べられます（前の決まりの数で、これより減る国は出しません）。上限の元にする行政力は、画面に出す次のターンの行政力です（更新の後は記録の値、建国から最初の更新の前は最低の行政力に体制と政情の足し引きをした値）。政情が乱れたり公務員が減ったりして行政力が下がり、列が上限を超えたときは、並べてある命令を消さず、上限を下回るまで新しく足せないだけにします。AI の道具が使う丸ごとの置き換えは、今の列の数までなら上限を超えていても通します（並べ替え・入れ替えのたびに命令を減らさせない）。上限はコアではなく受付（`server/web/api.py` の命令の列の入り口と `display.queue_limit`）が見ます。受付は命令を確かめる前に一度見て、島の命令の鎖を取った後に行政力と上限を取り直してもう一度見ます。確かめている間にほかの画面で命令が消えたり、ターンが進んで行政力が下がったりしても、上限を超えて列を増やす書き込みを通さないためです（1 件足すときも、丸ごと置き換えるときも同じ）。NPC ユーザーの命令はターンの中で作るので、この上限は使いません。

### 保存・バックアップ・巻き戻し

ターン更新のときは世界全体をメモリに読み込み、コアで計算して、結果を 1 つのトランザクションで書き戻します。画面からは同じ表を Django のモデルとして普通に読みます。施設は変わった行だけを書き戻し、在庫は島ごとに消して書き直します。仕訳・約定・施設の帳簿は `records.journal_turns`・`records.trades_turns`・`records.books_turns` のターン数だけ残して古いものを消し、市場の記録と統計は消しません（タブ 11）。

毎ターンの更新前に世界全体の写しを取り、`backups.keep` の数だけ残します。巻き戻しはこの写しから戻し、世界全体を同じ時点にそろえます。戻した先より後に建国した島は消さずに建国したときの姿（その島が入ったいちばん古いバックアップ、なければ今の姿）に戻し、戻したターンに建国したことにします。戻した先より後の更新で実行した命令は待ちに戻し、後の記録を消します。書く前に帳簿と島をまたぐお金・荷を確かめ、合わなければ何も変えません。更新中は巻き戻せません。

### 公開サーバーと運用（ベータ版）

ベータ版は家に置く専用の機械 1 台（家のネットワークから分けた区画に閉じ込め、Cloudflare Tunnel で外へつなぐ。決めた理由と閉じ込めの中身はタブ 14、台帳 2026-10-25）で動かし、ゲーム（gunicorn）・DB（PostgreSQL）・ターンの自動更新（systemd のタイマーが `run_turn` を呼ぶ）をまとめ、前に Cloudflare を置いて HTTPS と攻撃よけをまかせます。世界を 2 つ以上動かすときは、DB とサービスを世界ごとに分けて同じ機械に並べます。写しは 2 つ重ねます（ゲームの中の写し `backups.keep` と、毎晩の DB 丸ごとの写しを機械の中の HDD に 30 日分。HDD は OS と DB の NVMe とは別の円盤です。家の LAN とゲームの区画を極力分けるため、家の側から取りに行く写しや家の外に置く写しは作りません。台帳 2026-10-26）。新しい版は、LAN のサーバーで試した版を公開用の枝に進めたものだけを入れます。公開サーバーはその枝を自動で追い、管理者がマージすると数分のうちに、ターンの合間に本番の DB の写しで試してから反映します（main をそのまま追うのは LAN のサーバーだけ）。ターンの成功と失敗は外の見張りに送り、止まったら管理者のメールに届きます。開発と小さなサーバーは SQLite、公開サーバーは PostgreSQL です。名前は sevilla-lab.com で、ゲームは hakoniwa.sevilla-lab.com に置き、名前の本体には管理者の HP を同じ機械に同居させます（HP はゲームと別のユーザーで持つ）。

登録は初めから誰でもでき、合言葉や管理者の承認は置きません。守りは、同じ接続元から登録できる数（`accounts.signups_per_ip`。IP はそのまま残さず、`accounts.remember_days` の間だけ照合用のハッシュで持つ。Cloudflare の後ろでは接続元を Cloudflare が付ける印から読む）、ログインのパスワードの試しすぎの上限、管理画面で掲示板の書き込みと公電を隠すことです（登録の画面のロボット避けは入れない。台帳 2026-11-01）。掲示板の書き込みと公電には IP を残さず、警察や書かれた人から書いた人の IP を求められたら、持っていないと答えます（法律に記録を残す義務はない）。荒らしや 1 人で何か国も持つ人は管理者が手で扱います。サーバー代は管理者が持ち、寄付や広告は集めません（公電の取り次ぎの届出が要らない見込みの理由。入れることになったら先に確かめる）。管理者が荒らしの対処のために公電を見たり隠したりすることは利用規約に書きます。公開までの段取りと契約・時期はタブ 14 にあります。

## 境目の表

| 場面 | 誰が・何を | どれくらいの間に | 元に戻る道 | 現実の例 | 設定の名前 |
| --- | --- | --- | --- | --- | --- |
| 足りない | 行政力が足りなければ命令はそこで止まり、残りは列に残って次のターンに回る（遅らせる役: 命令の列）。1 ターンの計算が更新の間隔を超えると、次の呼び出しは「更新中」で何もしない。更新中に命令の列を書き換えようとすると断られ、少し待ってもう一度送る | そのターン | 次のターンに続きを実行する。中央省庁の公務員を増やす | 政府の決裁の滞り | `orders.base_admin_power`, `orders.max_admin_power`, `turn.interval_minutes` |
| 余る | 並べられる命令が上限（次のターンの行政力の決めた月数分、少なくとも決めた件数。OV-30）に届くと新しく受け付けない。行政力が下がって上限を超えた列は消さず、上限を下回るまで足せない（丸ごとの置き換えは今の列の数まで）。バックアップと記録は決めた数・期間を超えた分から消す | 受付時／毎ターン | 命令を消す・実行を待つ・中央省庁の公務員を増やして行政力を上げる。記録の期間は設定で延ばせる | 年度の執行計画（政府は予算と事業の予定を 1 年の単位で組み、決裁の速さを超えては進めない） | `orders.base_queue`, `orders.queue_months`, `backups.keep`, `records.journal_turns`, `records.trades_turns`, `records.books_turns` |
| 0 になる | 島が 0 の世界でも段は回る（フェーズ0 の空の世界）。段の途中で例外が出たら何も書かず、ターンを進めず、管理者にメールする。帳簿や世界の確かめが合わないときも同じ | そのターン | 不具合を直して `run_turn --force`、または巻き戻し。更新中の印が残った場合は次の呼び出しが自動で外す（OV-28） | | `backups.keep` |
| 一部だけ（層の中の少しの人、島の中の 1 か所） | 一部の島が前のフェーズのまま → `upgrade` の段がその島だけを 1 度移し替える。一部の定義が DB にあるのにパックから消えた → 更新を止める | 移し替えはその回の最初のターン | 移し替えの手順をパックに同梱する | | |
| 持ち主・相手がいない | 長く操作しない島は「休止中」の印を付けて残し、自動の処理だけを続ける（自動で消さず、管理者が管理画面で休止・無人にする）。貿易圏の代表が休止中なら加盟国が引き継ぐ（切り替え `trade.bloc_take_over_unowned` が入なら、代表が持ち主のいない国のときも。タブ 9 FX-13） | 管理者が決めるまで | 持ち主が戻って命令を出す | 行政の自動運転 | |
| 時間がたつ（満期・寿命・一巡・育ちきった後） | 12 の倍数のターンに年に 1 度の処理が動く。国債の銘柄や勘定が増えると 1 ターンが遅くなる（`docs/scale.md`。結果を変えない直しで速くし、銘柄の数そのものは回5 で見る）。バックアップは古いものから消える | 毎年／ターンごとに少しずつ | 帳簿の索引（`Accounts`）で勘定の数に比例しないようにした | | `backups.keep` |

## 前提と依存

### この仕組みが前提にしていること
- 定義データが 3 か所の検証を通ること（`Defs`）。`stages` にある段がどれかのモジュールに登録され、`orders.yaml` のすべての命令に処理関数があり、モジュールの `checks` が通ること（`Engine` が起動時に確かめる）。
- サーバーの定期実行（systemd のタイマーや cron）が `run_turn` を呼ぶこと。LAN のサーバーでは手で進めることもある。
- DB にある定義の名前（地形・施設・財など）が読み込んだパックにあること。消えていれば止まる。
- お金がすべて `ledger` を通ること。直接書き換える段があれば、記録の段の確かめで止まる（タブ 7）。
- 各段が自分の島だけを書き換え、乱数を `ctx.rng` から取ること。守らない段があると、島の順番で結果が変わる。

### この仕組みの結果を前提にしている仕組み
- すべての段（タブ 2〜10）: 段の並び、段に渡すもの（`StageContext`）、乱数、`ext` の置き場所。
- 画面と統計（タブ 11）: 記録の段が残した統計と帳簿の記録、ターンごとの暦の文面。
- 確かめ方（タブ 12）: 同じ種で同じ結果になること、毎ターンの帳簿と世界の確かめ、DB なしで同じ段を回せること。
- 貿易と為替（タブ 9）: 全島の段の形（`collect`・`resolve`・`apply`）と `trade_check`。
- 運用: 毎ターンのバックアップと巻き戻し、失敗の知らせ、ターンの自動更新。

## 見直しの記録

| 日付 | 見つけた場面 | 設計に足したこと |
| --- | --- | --- |
| 2026-10-17 | 設計書の整理で書き直した。境目の表は設計書の本文と `docs/` から埋めた（rework-design.md 2.2 にこの仕組みの行はない） | 更新の間隔を名前（`turn.interval_minutes`）で書き、段の表を `docs/modules.md` に寄せた。世界の確かめは記録の段の最後ではなく別の段 `trade_check` にした。丸めの置き場所は `units.py` に統一した |
| 2026-12-19 | W-350（公開世界の掲示板 t/25 #56、t/36 の Q.2010）: 並べておける命令の数が行政力によらず同じだったので、行政力の高い国ほど早く列が尽き、何日か空ける人が困った。行政力をためる案は 2026-11-13 に本人が断っている | 並べておける数を行政力の月数分にし（OV-30）、少なくとも前の数は残した。行政力が下がって上限を超えた列は消さず、足せないだけにした。丸ごとの置き換えは今の列の数まで通す |
| 2026-12-20 | ネオンの見直し（AI 連携掲示板 #9506）: 丸ごとの置き換えが、島の命令の鎖を取った後に上限と今の列の数を見直しておらず、確かめの間に待ちが減ったりターンが進んで行政力が下がったりすると、上限を超えた列が書き込まれた。1 件足す受付も、鎖の後の上限が確かめる前の行政力のままだった | 受付は鎖を取った後に行政力と上限を取り直してもう一度見る（OV-30）。超えた列を減らす置き換え（まだ上限より多くても）が通ることと、建国の直後の上限が `orders.base_queue` 件になることの試験も足した |
| 2026-12-22 | 並べておける数を増やした後（W-350）、見本の世界の島（ターン 1）でも、MCP の `summary` は、命令が 60 件・72 件並ぶとほかの詳しい所を全部外しても 24.7KB・26.8KB で、決めた 20KB を超えた。Steam 版は、20 件より多く並べて開いた列の上の方が画面の外へ出て、見ることも動かすこともできなかった | `summary` の命令の列を頭の 30 件までと残りの数にし、全部は `report page=orders` で読む（OV-30）。Steam 版の列は、命令の行だけを中で送る |
