"""株式市場の段 1（設計書 16）の、切と入の比べ（stocks-s2-1207）。元は w331b-1206 の台本。
版はパッチ無し（台本が config の raw の stocks.enabled を書き換える）。

    python st_probe.py --arm off|on --scenario small --seed 1 --turns 500 --name st-off-full-small-s1
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter

from hakoniwa_core import simulate
from hakoniwa_core.economy import books, shares, stocks
from hakoniwa_core.economy import companies as co

EVERY = 10
LONG_RUN = 3  # 品切れが何ターン続いたら「長い品切れ」か
ARMS = {"off": False, "on": True}
LAYERS = ("owners", "engineers", "general")
OFFER_KINDS = (
    "stock_offering_announced",
    "stock_offered",
    "stock_offered_part",
    "stock_offering_cancelled",
    "stock_offering_dropped",
    "stock_listed",
    "stock_delisted",
)
STREAK = 6  # 値幅いっぱいの動きが同じ向きに何か月続いたら記録するか


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    on = ARMS[arm]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    # 37 ターン目からの島×ターン、失業 20% 超えの数、失業率の合計（平均を出す）
    jobless_watch = {"island_turns": 0, "over20": 0, "sum": 0.0}
    rows: list[dict] = []
    found_rows: dict[str, list] = {}  # 島 → [ターン, 失業, GDP, 純公的債務, 物価, 経済の形]
    short = {"turns": Counter(), "long_turns": Counter(), "long_events": Counter()}
    blocks: Counter = Counter()  # 参入が止まったわけ（島×ターン）
    block_turns = {"island_turns": 0}
    books_watch = {"gdp_gap": 0, "share_problems": 0, "examples": []}
    spend: dict[str, list] = {}  # 島 → 月々の家計の実質の消費（37 ターン目から）
    cpi_seen: dict[str, list] = {}  # 島 → 月々の物価指数
    market = {
        "open_turns": 0,  # 取引所が動いた島×ターン
        "listed_turns": 0,  # 取引所が動いていて、上場企業のある島×ターン
        "traded_turns": 0,  # そのうち、売り買いのあった島×ターン
        "active_turns": 0,  # そのうち、売買代金が時価総額の 0.1% 以上の島×ターン
        "venue_turns": 0,  # 取引所のある島×ターン
        "opened": 0,
        "closed": 0,
        "events": Counter(),
        "volume": 0,
        "turnover": 0,
        "fees": 0,
        "raised": 0,
        "offers": [],  # [ターン, 島, 文の種類, 売り出した株, 売れた株, 額]
        "seized": 0,
        "seized_turns": 0,
        "pledge_write_off": 0,
        "listed_last": {},
        "cap_last": {},
    }
    had_venue: dict[int, bool] = {}
    quotes: list[list] = []  # [ターン, 島, 企業, 値段, 資本家階級の値踏み, 一般の層の値踏み, PER]
    last_price: dict[str, int] = {}
    run_len: dict[str, list] = {}  # 島:企業 → [向き, 続いた月数, 始まりのターン, 始まりの値段]
    streaks: list[list] = []  # [島:企業, 向き, 月数, 始まりのターン, 始まりの値段, 終わりの値段]
    index_rows: dict[str, list] = {}  # 島 → 月々の株価指数（値のある月だけ [ターン, 指数]）

    def load_game(path=None):
        game = original(path)
        game.config.raw["stocks"]["enabled"] = on
        config = game.config
        band = config.get("stocks.band")
        run = game.engine.run_turn

        def close_run(key, price):
            cur = run_len.pop(key, None)
            if cur is not None and cur[1] >= STREAK:
                streaks.append([key, cur[0], cur[1], cur[2], cur[3], price])

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                key_i = str(island.id)
                regime = island.regime.get("economy", "?")
                for good, n in (island.economy.ext.get("shortage", {}) or {}).items():
                    short["turns"][good] += 1
                    if n >= LONG_RUN:
                        short["long_turns"][good] += 1
                    if n == LONG_RUN:
                        short["long_events"][good] += 1
                if t <= 120:
                    found_rows.setdefault(key_i, []).append([
                        t, s.get("unemployment", 0) or 0, s.get("gdp", 0) or 0,
                        s.get("net_public_debt", 0) or 0, s.get("cpi", 0) or 0, regime,
                    ])
                cpi = s.get("cpi", 0) or 0
                if t >= 37:
                    jobless_watch["island_turns"] += 1
                    jobless_watch["sum"] += s.get("unemployment", 0) or 0
                    if (s.get("unemployment", 0) or 0) > 0.2:
                        jobless_watch["over20"] += 1
                    if cpi:
                        hh = books.sector(island, books.HOUSEHOLDS)
                        bought = sum(hh.get(k, 0) for k in ("goods", "electricity", "freight"))
                        spend.setdefault(key_i, []).append(bought * 100.0 / cpi)
                if cpi:
                    cpi_seen.setdefault(key_i, []).append(cpi)
                block = island.economy.finance.get("entry_block") or {}
                block_turns["island_turns"] += 1
                if block.get("reason"):
                    blocks[block["reason"]] += 1
                if abs((s.get("gdp", 0) or 0) - (s.get("gdp.spending", 0) or 0)) > 1:
                    books_watch["gdp_gap"] += 1
                    if len(books_watch["examples"]) < 10:
                        books_watch["examples"].append([t, island.id, "gdp_gap"])
                if t % 12 == 0:
                    bad = shares.problems(island)
                    if bad:
                        books_watch["share_problems"] += len(bad)
                        if len(books_watch["examples"]) < 10:
                            books_watch["examples"].append([t, island.id, str(bad[0])[:200]])
                # --- 株式市場（切の腕では何も数えない） ---
                venue = stocks.exchange(island, config)
                before = had_venue.get(island.id, False)
                if venue is not None and not before:
                    market["opened"] += 1
                if venue is None and before:
                    market["closed"] += 1
                had_venue[island.id] = venue is not None
                if venue is not None:
                    market["venue_turns"] += 1
                if s.get("stocks.open"):
                    market["open_turns"] += 1
                for k in ("volume", "turnover", "fees", "raised"):
                    market[k] += s.get(f"stocks.{k}", 0) or 0
                if s.get("stocks.open") and (s.get("stocks.listed", 0) or 0) > 0:
                    market["listed_turns"] += 1
                    cap_now = s.get("stocks.market_cap", 0) or 0
                    if (s.get("stocks.volume", 0) or 0) > 0:
                        market["traded_turns"] += 1
                    if cap_now > 0 and (s.get("stocks.turnover", 0) or 0) * 1000 >= cap_now:
                        market["active_turns"] += 1
                seized = s.get("loans.pledge_seized", 0) or 0
                if seized:
                    market["seized"] += seized
                    market["seized_turns"] += 1
                market["pledge_write_off"] += s.get("loans.pledge_write_off", 0) or 0
                for entry in island.log:
                    if entry.kind in OFFER_KINDS or entry.kind.startswith("exchange_"):
                        market["events"][entry.kind] += 1
                    if entry.kind in ("stock_offered", "stock_offered_part"):
                        market["offers"].append([
                            t, island.id, entry.kind, entry.args.get("offered", entry.args.get("shares")),
                            entry.args.get("shares"), entry.args.get("amount"),
                        ])
                listed = stocks.listed(island) if on else []
                market["listed_last"][key_i] = len(listed)
                market["cap_last"][key_i] = s.get("stocks.market_cap", 0) or 0
                index = s.get("stocks.index")
                if index:
                    index_rows.setdefault(key_i, []).append([t, index])
                worths = co.net_worths(island) if listed and t % EVERY == 0 else {}
                seen = set()
                for number in listed:
                    rec = co.record(island, number)
                    price = rec.get(stocks.PRICE, 0) or 0
                    key = f"{island.id}:{number}"
                    seen.add(key)
                    prev = last_price.get(key)
                    last_price[key] = price
                    if prev and price and s.get("stocks.open"):
                        move = price / prev - 1
                        way = 1 if move >= band * 0.95 else (-1 if move <= -band * 0.95 else 0)
                        cur = run_len.get(key)
                        if way and cur is not None and cur[0] == way:
                            cur[1] += 1
                        else:
                            close_run(key, prev)
                            if way:
                                run_len[key] = [way, 1, t, prev]
                    if t % EVERY == 0 and price:
                        worth = worths.get(number, 0)
                        fv = {
                            layer: stocks.fair_value(
                                island, config, number, stocks.premium_of(config, layer), worth
                            )
                            for layer in ("owners", "general")
                        }
                        earned = stocks.annual_earnings(rec)
                        per = price * max(1, shares.issued(rec)) / earned if earned > 0 else None
                        quotes.append([
                            t, island.id, number, price, fv["owners"], fv["general"],
                            None if per is None else round(per, 2),
                        ])
                for key in [k for k in run_len if k.startswith(f"{island.id}:") and k not in seen]:
                    close_run(key, last_price.get(key, 0))
            if t % EVERY == 0:
                rows.extend(_rows(world))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for key, cur in list(run_len.items()):
        if cur[1] >= STREAK:
            streaks.append([key, cur[0], cur[1], cur[2], cur[3], last_price.get(key, 0)])
    out = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "jobless_watch": jobless_watch,
        "found_rows": found_rows,
        "blocks": dict(blocks),
        "block_turns": block_turns,
        "books_watch": books_watch,
        "spend_swing": {k: _swing(v) for k, v in spend.items()},
        "inflation_max": {k: _inflation_max(v) for k, v in cpi_seen.items()},
        "market": {**market, "events": dict(market["events"])},
        "quotes": quotes,
        "streaks": streaks,
        "index_fall": {k: _fall(v) for k, v in index_rows.items()},
    }
    with open(f"{name}.st.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


def _swing(values: list[float]) -> float | None:
    """月々の実質の消費の、前の月からの変わり方（対数の差）の標準偏差。"""
    steps = [math.log(b / a) for a, b in zip(values, values[1:], strict=False) if a > 0 and b > 0]
    if len(steps) < 12:
        return None
    mean = sum(steps) / len(steps)
    return math.sqrt(sum((x - mean) ** 2 for x in steps) / len(steps))


def _inflation_max(values: list[float]) -> float | None:
    """12 か月の物価上昇率の最大。"""
    found = [values[i] / values[i - 12] - 1 for i in range(12, len(values)) if values[i - 12] > 0]
    return max(found) if found else None


def _fall(rows: list[list]) -> list | None:
    """株価指数の、山からのいちばん大きい下げ [下げの割合, 山のターン, 底のターン]。"""
    best, peak, peak_t = None, None, None
    for t, value in rows:
        if peak is None or value > peak:
            peak, peak_t = value, t
        elif peak > 0:
            fall = 1 - value / peak
            if best is None or fall > best[0]:
                best = [round(fall, 4), peak_t, t]
    return best


def _rows(world) -> list[dict]:
    groups: dict[str, list] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row = {
            "turn": world.turn,
            "regime": regime,
            "islands": len(islands),
            "population": 0,
            "gdp": 0.0,
            "cpi_sum": 0.0,
            "island_real": {},  # 島ごとの実質 GDP（同じ島どうしの比の中央値を出すため）
            "listed": 0,
            "market_cap": 0,
            "held": {},
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            if cpi:
                row["island_real"][str(island.id)] = gdp * 100.0 / cpi
            row["cpi_sum"] += cpi
            row["listed"] += s.get("stocks.listed", 0) or 0
            row["market_cap"] += s.get("stocks.market_cap", 0) or 0
            for key, value in s.items():
                if key.startswith("stocks.held."):
                    group = key[len("stocks.held."):]
                    row["held"][group] = row["held"].get(group, 0) + value
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
