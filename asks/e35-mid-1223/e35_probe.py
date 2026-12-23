"""鉄くずと都市鉱山（recycling.enabled、FM-88・台帳 W-58 の E35）の入と切を、台帳の 15 個の切り替えを入に
した土台で比べる測り（e35-elec-1222）。前の測り e35-mi70-1221 の後に直した不具合（標準の計画が、くずからの
鋼鉄と銅を「島で作れる物」に数え、原料の来ない作り方で建てていた）の入った版で、2 つの世界を回す。

- --world std: ふつうの測りの世界（full 16 組）。前の測りと同じ
- --world elec: 電子機器が手に入る世界（同じ 16 組）。前の測りの世界には電子機器を作る国も売る人もなく、アルミ版の
  自動化（MI-70）も銅くずも両方の腕で 0 だったので、MI-70 との重なりを見ていなかった。＊試しの側だけで変えること
  （切と入に同じ。ゲームの計算は変えない）: 電子機器だけは、海外の商人と同じ値段（初めの値段 ×
  foreign_merchant.multiplier × 島の物価）で、1 ターンに商人の上限と同じ量まで、減らさず去らずに売りに来る
  （trade.merchant.offers に足す）。民営の作り方の見直しと参入の「島で手に入る財」（EntryExit._supplied）に
  電子機器を足す（mi70-alu-elec-1220 と同じ形）
- どちらの世界も、全部の腕で台帳の 15 個の切り替え（switches-on3-1222 と同じ表。下の SWITCHES）を入にする。
  切（off）= 鉄くずと都市鉱山だけ切、入（on）= 鉄くずと都市鉱山も 1 ターン目から入、途中から入（mid）= 切で回した
  世界を、下の FLIP のターンから入にする（MI-70・FX-102・FM-82 はどの腕も既定の入）
- mid の入にし方: 鉄くず・銅くず・回収業者・電炉は、設定が入のときだけ定義に読み込まれる。そこで、切の設定・定義・
  計算と、入の設定・定義・計算を両方読み込んでおき、FLIP の前のターンが終わった所で丸ごと入の物へ替える（サーバーを
  入の設定で起動し直したのと同じ。世界の側には何も足さない）

simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 都市鉱山: くずごと、計画経済／ほか・期間ごとの、捨てた量・集めた量・失われた量・使った量と、期間の終わりの量
- 都市鉱山に入れた物を、捨てた財ごとに（recycling.discard に渡った財と量。使い終えた電子機器は electronics）
- 施設: 回収業者・電炉・製鉄所・銅の精錬所・造船所・自動車部品工場・電子機器工場の、作り方ごとの施設×ターンと
  大きさの和、電炉の稼働率の和、回収業者と銅の精錬所の作り方ごとの稼働率の和
- 電子機器で自動化した作り方（automated・aluminium_automated）の施設×ターン（全部の施設）
- 電子機器・銅・銅くず・鉄くずの市場の、買いたい量と売買の量
- 生産: 鋼鉄・銅・鉄鉱石・銅鉱石・アルミ・電子機器の産出
- 値段: 電炉のある島の 鉄くず ÷ 鋼鉄、銅くずの作り方のある島の 銅くず ÷ 銅 の値段の比と、最後のターンの財ごとの
  値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）
- 失業率、倒産と撤退、実質の産出、くずを除いた実質の産出、実質 GDP、最後の 50 ターンの平均の実質 GDP、
  最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人
- 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py をそのまま）
- 途中から入の腕が入にするターンで切った数（After。どの腕も同じターンで切る。15 個を入にする PR へのネオンの
  見直し #9741 の 1 を、E35 にも当てた）: その後だけの崩れ・層ごとの飢えと、ターンごとの記録 track（下の TRACK）

    python e35_probe.py --world std|elec --arm off|on|mid --scenario plan --seed 1 --turns 500 \\
        --name e35e-elec-on-full-plan-s1 [--flip 31]
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from unmet_reference import Unmet  # noqa: E402

from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core import gate, measure, simulate  # noqa: E402
from hakoniwa_core.config import default_config_path, load_config  # noqa: E402
from hakoniwa_core.dates import world_calendar  # noqa: E402
from hakoniwa_core.defs import load_defs  # noqa: E402
from hakoniwa_core.economy import companies, recycling  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.game import Game  # noqa: E402
from hakoniwa_core.modules import build_registry  # noqa: E402
from hakoniwa_core.modules import firms as firms_mod  # noqa: E402
from hakoniwa_core.modules import market as market_mod  # noqa: E402
from hakoniwa_core.trade import merchant  # noqa: E402
from hakoniwa_core.turn import Engine  # noqa: E402

SCRAPS = ("iron_scrap", "copper_scrap")
KINDS = (
    "scrap_yard",
    "electric_furnace",
    "steel_mill",
    "copper_smelter",
    "shipyard",
    "auto_parts_plant",
    "electronics_plant",
)
RATED = ("scrap_yard", "copper_smelter")  # 作り方ごとの稼働率の和も数える施設
MADE = ("steel", "copper", "iron_ore", "copper_ore", "aluminium", "electronics")
PRICED = (
    "steel",
    "copper",
    "iron_ore",
    "iron_scrap",
    "copper_scrap",
    "aluminium",
    "electronics",
)
LOGS = ("facility_closing", "facility_bankrupt")
EXPANDED = "facility_expanded"  # 建て増しの工事の完成のログ
ENTRIES = ("private_entry", "private_entry_small")  # 民営の参入のログ（small は FM-85 の小さい工場）
ENTRY_COLUMNS = {"scrap_yard": "yards", "electric_furnace": "furnaces", "steel_mill": "mills"}
ALU_AUTO = "aluminium_automated"
ELECTRONICS = "electronics"
AUTOMATED = ("automated", ALU_AUTO)  # 電子機器で自動化した作り方
MARKETS = (ELECTRONICS, "copper", "copper_scrap", "iron_scrap")
# mid の腕で入にするターン（--turns → このターンの計算から入。--flip で替えられる）。switches-on3-1222 と同じ
FLIP = {500: 301, 300: 151}
# ターンごとの記録（track の 1 行）の並び。くずと製鉄所の数は島の和、値段は島の中央値
TRACK = (
    "real_gdp",  # 実質 GDP の合計
    "cpi",  # 物価指数の島の平均
    "population",
    "starved",  # 飢えで亡くなった人
    "entries",  # 民営の参入の全部（建て増しは入れない）
    "yards",  # うち回収業者
    "furnaces",  # うち電炉
    "mills",  # うち製鉄所
    "failures",  # 倒産と撤退の全部
    "mill_failures",  # うち製鉄所
    "steel",  # 鋼鉄の産出
    "scrap_in",  # 都市鉱山に入った鉄くず
    "scrap_got",  # 回収業者が集めた鉄くず
    "scrap_used",  # 電炉が使った鉄くず
    "steel_price",  # 鋼鉄の値段 ÷ 初めの値段（市場経済・混合経済の島）
    "scrap_ratio",  # 鉄くず ÷ 鋼鉄 の値段（同じ島）
    "scrap_ratio_planned",  # 鉄くず ÷ 鋼鉄 の値段（計画経済の島の公定価格）
)
# どの腕でも入にする台帳の切り替え（名前, 入の値）。switches-on3-1222 の台本の表と同じ
SWITCHES = (
    ("firms.receiver_awaits_cargo", True),
    ("trade.bloc_average_buyers", True),
    ("trade.order_funding", True),
    ("loans.pledge_keep_food", True),
    ("household.food_within_budget", True),
    ("power.owners_keep_food", True),
    ("firms.small_entry.enabled", True),
    ("household.food_share_pass", True),
    ("firms.closing_repay.enabled", True),
    ("firms.grid_hookup", True),
    ("founding.carried_inputs.chemicals", 30),
    ("housing.eviction.enabled", True),
    ("trade.reexport_unsold_imports", True),
    ("market.food_unmet_signal", True),
    ("firms.entry_spare", True),
)



class Falls:
    """崩れの種類 firm_cascade（1 つの企業の施設が 3 か月のうちに 3 つ以上、差し押さえになった）と同じ数え方
    （gate の _watch_firms）で、当たったときの施設の種類を書く。島の状態は読むだけ。"""

    def __init__(self):
        self.firms = {}  # 島 → {施設: 企業}（前のターンに動いていた民営の施設）
        self.falls = {}  # 島 → [(ターン, 企業, 施設の種類)]
        self.out = []  # [ターン, 島, 企業, [施設の種類]]

    def island(self, island, turn):
        before, now = self.firms.get(island.id, {}), {}
        falls = self.falls.setdefault(island.id, [])
        for f in island.facilities:
            firm = companies.private_firm_of(island, f)
            if "foreclosed" in f.economy:
                if f.id in before:
                    falls.append((turn, before[f.id], f.kind))
            elif firm is not None and f.built and "closing" not in f.economy:
                now[f.id] = firm
        self.firms[island.id] = now
        falls[:] = [x for x in falls if x[0] > turn - gate.FIRM_CASCADE_TURNS]
        for firm, n in Counter(x[1] for x in falls).items():
            if n >= gate.CASCADE_MIN:
                kinds = sorted(kind for _, owner, kind in falls if owner == firm)
                self.out.append([turn, island.id, firm, kinds])


def set_switch(raw: dict, path: str, value) -> None:
    """game.yaml の値を 1 つ替える。名前が無いか型が違えば止める（書き間違いのまま回さない）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    old = d[keys[-1]]
    if isinstance(old, bool) != isinstance(value, bool) or not isinstance(value, type(old)):
        raise TypeError(f"{path}: {old!r} → {value!r}")
    d[keys[-1]] = value


def install_supply() -> None:
    """試しの側だけ: 電子機器を、海外の商人と同じ値段で、商人の上限の量まで、減らさず去らずに売りに来させ、
    民営の見直しと参入の「島で手に入る財」に数える（切と入に同じ。mi70-alu-elec-1220 と同じ形）。"""
    original = merchant.offers

    def offers(island, defs, config, turn):
        out = [o for o in original(island, defs, config, turn) if o[0] != ELECTRONICS]
        if island.has_economy and ELECTRONICS in defs.goods:
            base = initial_prices(defs, config, merchant.base_resources(island))
            qty = merchant.reach(island, merchant.cap_of(defs, ELECTRONICS))
            price = merchant.scale_price(
                base.get(ELECTRONICS, 1), merchant.multiplier(island, config, turn)
            )
            if qty > 0:
                out.append((ELECTRONICS, qty, price))
        return sorted(out)

    merchant.offers = offers
    supplied = firms_mod.EntryExit._supplied

    def with_electronics(island, ctx):
        return supplied(island, ctx) | {ELECTRONICS}

    firms_mod.EntryExit._supplied = staticmethod(with_electronics)


class Running:
    """simulate に渡す、動いているゲーム。mid の腕では、途中で中身を入の物へ丸ごと替える。"""

    def __init__(self, game: Game) -> None:
        self.game = game

    config = property(lambda self: self.game.config)
    defs = property(lambda self: self.game.defs)
    registry = property(lambda self: self.game.registry)
    engine = property(lambda self: self.game.engine)
    calendar = property(lambda self: self.game.calendar)


def remember(cls, seen: list) -> None:
    """simulate の中で作られる記録の係（Recorder・Measure）を seen に入れておく（mid で定義を替えるため）。"""
    original = cls.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    cls.__init__ = init


class After:
    """途中から入の腕が入にするターン start で切った数え（どの腕も同じターンで切る。読むだけ。数え方は
    switches-on3b-1222 の台本の After と同じ）。全期間の合計では、入にする前の共通の期間で悪くなった分が薄まる
    （崩れは島×種類ごとに 1 回しか数えないので、前に当たった島で後から悪くなった分も見えない）。"""

    def __init__(self, start: int | None) -> None:
        self.start = start
        self.seen: set[tuple[int, str]] = set()
        self.out: dict = {
            "start": start,
            "hits": {},  # 崩れの種類 → start から後に当たった島の数（前に当たった島も数える）
            "hit_turns": {},  # 崩れの種類 → 当たった島×ターン
            "starved": {},  # "層|pre か post" → 飢えで亡くなった人
            "underfed": {},  # "層|pre か post" → 食べられた割合 0.95 未満の島×ターン
        }

    def install(self) -> None:
        me, out = self, self.out
        if self.start is None:
            return
        original = gate.Watch.hit

        def hit(watch, kind, turn, what="", since=None):
            again = kind in watch.hits and watch.hits[kind].last == turn
            original(watch, kind, turn, what, since)
            if turn >= me.start and not again:
                add(out["hit_turns"], kind, 1)
                if (id(watch), kind) not in me.seen:
                    me.seen.add((id(watch), kind))
                    add(out["hits"], kind, 1)

        gate.Watch.hit = hit

    def island(self, island, turn: int) -> None:
        if self.start is None:
            return
        seg = "post" if turn >= self.start else "pre"
        for k, v in island.stats.items():
            if not k.startswith("layer."):
                continue
            _, layer, *what = k.split(".")
            if what == ["starved"] and v:
                add(self.out["starved"], f"{layer}|{seg}", v)
            elif what == ["food"] and v < 0.95:
                add(self.out["underfed"], f"{layer}|{seg}", 1)


def middle(values: list[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str, default: str | None = None) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    world_kind, rest = take(rest, "--world")
    flip_arg, rest = take(rest, "--flip")
    turns_arg, _ = take(rest, "--turns")
    if arm not in ("off", "on", "mid") or world_kind not in ("std", "elec") or not name:
        print("--world std|elec と --arm off|on|mid と --name が要る", file=sys.stderr)
        return 2
    start_after = int(flip_arg) if flip_arg else FLIP.get(int(turns_arg or 0))
    flip = None
    if arm == "mid":
        flip = start_after
        if flip is None or flip < 2:
            print("mid は --turns 500 か 300 だけ（ほかのときは --flip が要る）", file=sys.stderr)
            return 2
    out: dict = {
        "arm": arm,
        "flip": flip,  # mid の腕で入にするターン
        "flipped": None,  # mid の腕で、実際に入の物へ替えた後の最初のターン
        "track_names": list(TRACK),
        "track": [],  # ターンごとの TRACK の並びの値
        "world": world_kind,  # std = ふつうの測りの世界、elec = 電子機器が手に入る世界
        "recycling": None,  # 最後のターンの計算が読んだ recycling.enabled
        "aluminium_versions": None,  # 読み込んだ automation.aluminium_versions（どの腕も入）
        "import_due_bid": None,  # 読み込んだ fx.import_due_bid（FX-102。どの腕も既定のまま）
        "supplied_input_limit": None,  # 読み込んだ market.supplied_input_limit（FM-82。同じ）
        "switches": {},  # 読み込んだ台帳の 15 個の値（どの腕も入）
        "args": rest,
        "turns": 0,
        "discarded": {},  # "scrap|grp|period" → 都市鉱山に入った量
        "discarded_from": {},  # "捨てた財|grp|period" → recycling.discard に渡った量（単位）
        "collected": {},  # "scrap|grp|period" → 回収業者が集めた量
        "lost": {},  # "scrap|grp|period" → 集めないまま失われた量
        "used": {},  # "scrap|grp|period" → 電炉と銅くずの精錬が使った量
        "mine_end": {},  # "scrap|grp|period" → 期間の終わりの都市鉱山の量（島の和）
        "facilities": {},  # "kind/recipe|grp|period" → 施設×ターン
        "sizes": {},  # "kind/recipe|grp|period" → 施設の大きさ（1 が全力の 1 つ）× ターンの和
        "furnace_rate": {},  # "grp|period" → 電炉の稼働率（1000 分の 1）の和
        "recipe_rate": {},  # "kind/recipe|grp|period" → 回収業者と銅の精錬所の稼働率（1000 分の 1）の和
        "auto_all": {},  # "kind|recipe|grp|period" → 電子機器で自動化した作り方の施設×ターン（全部の施設）
        # 鉄くずの "S|grp|period" → 続けて集められる量の和、"C|…" → 業者の全力の和、"worn|…" → その設備の傷みを
        # 除いた分（島×ターン。S の 0 の島も）、"expanded|…" → 回収業者の建て増しの完成の数
        "yard_room": {},
        "market": {},  # "demand|good|grp|period"・"volume|good|grp|period" → 買いたい量と売買の量
        "copper_ratio_sum": {},  # "period" → 銅くずの作り方のある島の 銅くず ÷ 銅 の値段の比の和
        "copper_ratio_n": {},  # "period" → その島×ターン
        "made": {},  # "good|grp|period" → 産出
        "scrap_ratio_sum": {},  # "period" → 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比の和
        "scrap_ratio_n": {},  # "period" → その島×ターン
        "scrap_ratio_end": None,  # 最後のターンの中央値
        "unemployment": {},  # "grp|period" → 失業率の和（島×ターン）
        "island_turns": {},  # "grp|period" → 島×ターン
        "failures": {},  # "log|kind|grp|period" → 倒産・撤退の数（kind は施設の種類か all）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_no_scrap": {},  # "grp|period" → くずを除いた実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "price_end": {},  # 財 → 最後のターンの値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    now_period = {"p": period(1)}
    ref = Unmet(market_mod)
    ref.install()  # market._by_group を包む（同じ注文を分けて足すだけ）
    falls = Falls()
    late = After(start_after)
    late.install()  # gate.Watch.hit を包む（崩れの当たりを start の後だけ数え直すだけ）

    original_discard = recycling.discard

    def discard(island, config, goods):
        # 都市鉱山に入れる物を、捨てた財ごとに数える（入のときだけ。渡った物をそのまま元へ渡す）
        if recycling.enabled(config):
            grp = "planned" if island.regime.get("economy") == "planned" else "other"
            for good, qty in goods.items():
                if qty > 0:
                    add(out["discarded_from"], f"{good}|{grp}|{now_period['p']}", qty / 1000)
        return original_discard(island, config, goods)

    # 呼ぶ側はどれもモジュールの名前 recycling.discard を引く（recycling.py の中は大域の名前）
    recycling.discard = discard
    watchers: list = []
    if flip is not None:
        for cls in (gate.Recorder, measure.Measure):
            remember(cls, watchers)

    def build(path, on: bool) -> Game:
        # 新しい財と施設は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        for path_, value in SWITCHES:
            set_switch(config.raw, path_, value)
        set_switch(config.raw, "recycling.enabled", on)
        out["switches"] = {path_: config.get(path_) for path_, _ in SWITCHES}
        out["aluminium_versions"] = config.get("automation.aluminium_versions")
        out["import_due_bid"] = config.get("fx.import_due_bid")
        out["supplied_input_limit"] = config.get("market.supplied_input_limit")
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        assert ("scrap_yard" in defs.facilities) == on
        # MI-70 はどの腕も入（入でない版なら、この測りは意味がないので止める）
        assert out["aluminium_versions"] is True
        assert ALU_AUTO in defs.facilities["shipyard"]["recipes"]
        assert ALU_AUTO in defs.facilities["auto_parts_plant"]["recipes"]
        return game

    later: dict = {}  # mid の腕で使う、動いているゲームと入のゲーム

    def load_game(path=None):
        running = Running(build(path, arm == "on"))
        count(running.game)
        if flip is not None:
            later.update(running=running, on=build(path, True))
            count(later["on"])
        return running

    def switch(world) -> None:
        """mid の腕: 次のターンから入。設定・定義・計算を丸ごと入の物へ替え、記録の係の定義も替える。
        初めの値段（記録の重み）は切のときの値のままで、くずの分だけ足す。"""
        game = later["on"]
        later["running"].game = game
        out["flipped"] = world.turn + 1
        fresh = {
            i.id: initial_prices(game.defs, game.config, i.resources)
            for i in world.islands.values()
        }
        for w in watchers:
            for part in (w, getattr(w, "watch", None)):  # Measure の中の戦争の見張りも
                if hasattr(part, "defs"):
                    part.defs, part.config = game.defs, game.config
        books = [prices0]
        books += [w.initial for w in watchers if isinstance(w, gate.Recorder)]
        books += [w.prices for w in watchers if isinstance(w, measure.Measure)]
        for book in books:
            for i in book:
                book[i] = {**fresh.get(i, {}), **book[i]}
        for w in watchers:
            if isinstance(w, gate.Recorder):
                w.goods_list = list(game.defs.goods)

    def count(game) -> None:
        """game の run_turn を、数える物で包む。"""
        config, defs = game.config, game.defs
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            now_period["p"] = period(world.turn + 1)
            ref.new_turn()
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            out["recycling"] = config.get("recycling.enabled")
            died = out["starved"]
            row = dict.fromkeys(TRACK, 0.0)
            steel_price: list[float] = []
            scrap_ratio: dict[str, list[float]] = {"other": [], "planned": []}
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios: dict[str, list[float]] = {g: [] for g in PRICED}
            mine_now: dict[str, float] = {}
            scrap_end: list[float] = []
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                ref.island(island, key, start, food_goods)
                late.island(island, t)
                falls.island(island, t)
                s = island.stats
                row["steel"] += float(s.get("production.steel", 0) or 0)
                row["scrap_in"] += float(s.get("recycling.discarded.iron_scrap", 0) or 0)
                row["scrap_got"] += float(s.get("production.iron_scrap", 0) or 0)
                row["scrap_used"] += float(s.get("use.iron_scrap", 0) or 0)
                add(out["island_turns"], key, 1)
                add(out["unemployment"], key, float(s.get("unemployment", 0) or 0))
                for scrap in SCRAPS:
                    k = f"{scrap}|{key}"
                    add(out["discarded"], k, float(s.get(f"recycling.discarded.{scrap}", 0) or 0))
                    add(out["collected"], k, float(s.get(f"production.{scrap}", 0) or 0))
                    add(out["lost"], k, float(s.get(f"recycling.lost.{scrap}", 0) or 0))
                    add(out["used"], k, float(s.get(f"use.{scrap}", 0) or 0))
                    add(mine_now, k, float(s.get(f"recycling.urban_mine.{scrap}", 0) or 0))
                for good in MADE:
                    add(out["made"], f"{good}|{key}", float(s.get(f"production.{good}", 0) or 0))
                if recycling.enabled(config):
                    room, iron = out["yard_room"], SCRAPS[0]
                    add(room, f"S|{key}", recycling.sustained(island, config, iron) / 1000)
                    full = recycling.capacity(island, defs, iron)
                    add(room, f"C|{key}", full / 1000)
                    full = recycling.capacity(island, defs, iron, worn=True)
                    add(room, f"worn|{key}", full / 1000)
                furnace = scrap_smelter = False
                for f in island.facilities:
                    if not f.built or not fac.on_map(f):
                        continue
                    if f.recipe in AUTOMATED:
                        add(out["auto_all"], f"{f.kind}|{f.recipe}|{key}", 1)
                    if f.kind not in KINDS:
                        continue
                    add(out["facilities"], f"{f.kind}/{f.recipe}|{key}", 1)
                    add(out["sizes"], f"{f.kind}/{f.recipe}|{key}", float(fac.units(f)))
                    if f.kind in RATED:
                        add(out["recipe_rate"], f"{f.kind}/{f.recipe}|{key}", f.operating_rate)
                    if f.kind == "copper_smelter" and f.recipe == "scrap":
                        scrap_smelter = True
                    if f.kind == "electric_furnace":
                        furnace = True
                        add(out["furnace_rate"], key, f.operating_rate)
                now = island.economy.prices
                if now.get("iron_scrap") and now.get("steel"):
                    scrap_ratio[grp].append(now["iron_scrap"] / now["steel"])
                if grp == "other" and now.get("steel") and start.get("steel"):
                    steel_price.append(now["steel"] / start["steel"])
                if furnace and now.get("iron_scrap") and now.get("steel"):
                    ratio = now["iron_scrap"] / now["steel"]
                    add(out["scrap_ratio_sum"], p, ratio)
                    add(out["scrap_ratio_n"], p, 1)
                    scrap_end.append(ratio)
                if scrap_smelter and now.get("copper_scrap") and now.get("copper"):
                    add(out["copper_ratio_sum"], p, now["copper_scrap"] / now["copper"])
                    add(out["copper_ratio_n"], p, 1)
                for m in island.markets:
                    if m.good in MARKETS and (m.demand > 0 or m.volume > 0):
                        add(out["market"], f"demand|{m.good}|{key}", m.demand)
                        add(out["market"], f"volume|{m.good}|{key}", m.volume)
                for e in island.log:
                    if e.kind in ENTRIES:
                        row["entries"] += 1
                        column = ENTRY_COLUMNS.get((e.args or {}).get("facility", ""))
                        if column:
                            row[column] += 1
                    if e.kind == EXPANDED and e.args.get("facility") == "scrap_yard":
                        add(out["yard_room"], f"expanded|{key}", 1)
                    if e.kind not in LOGS:
                        continue
                    kind = e.args.get("facility", "")
                    row["failures"] += 1
                    row["mill_failures"] += kind == "steel_mill"
                    add(out["failures"], f"{e.kind}|all|{key}", 1)
                    if kind in KINDS:
                        add(out["failures"], f"{e.kind}|{kind}|{key}", 1)
                add(out["real_output"], key, gate.real_output(s, start))
                plain = {g: v for g, v in start.items() if g not in SCRAPS}
                add(out["real_output_no_scrap"], key, gate.real_output(s, plain))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                if grp == "other":
                    for g in PRICED:
                        if now.get(g) and start.get(g):
                            ratios[g].append(now[g] / start[g])
            for k, v in mine_now.items():
                out["mine_end"][k] = v  # 期間の終わりのターンの値が残る
            out["scrap_ratio_end"] = round(statistics.median(scrap_end), 4) if scrap_end else None
            out["price_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items() if v}
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            row.update(
                real_gdp=round(gdp),
                cpi=round(out["cpi_mean"], 3),
                population=int(pop),
                starved=out["starved"] - died,
                steel_price=middle(steel_price),
                scrap_ratio=middle(scrap_ratio["other"]),
                scrap_ratio_planned=middle(scrap_ratio["planned"]),
            )
            out["track"].append([round(v, 4) if isinstance(v, float) else v for v in row.values()])
            if flip is not None and t + 1 == flip:
                switch(world)
            return report

        game.engine.run_turn = run_turn

    if world_kind == "elec":
        install_supply()
    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(ref.out)
    out["after"] = late.out
    out["cascades"] = falls.out  # firm_cascade に当たったときの施設の種類
    with open(f"{name}.e35e.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.e35e.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
