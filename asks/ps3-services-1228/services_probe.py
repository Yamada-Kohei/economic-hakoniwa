"""ps3-services: 企業向けサービスの事業所と設備の保守（producer_services、設計書 17 の段 1。既定は切）を、切・建国から入・途中から
入で比べる。台本は ps2-services-1222 の services_probe.py に、賃金と料金の決まり（PS-06・PS-15）の効きを見る数を足した物。

- 腕: --arm off（切）・on（1 ターン目から入）・mid（切で回した世界を、FLIP のターンから入。公開世界は途中から入にする）
- mid の入にし方: 企業向けサービスの財と事業所は、設定が入のときだけ定義に読み込まれる。そこで、切と入の両方の設定・定義・
  計算を読み込んでおき、FLIP の前のターンが終わった所で丸ごと入の物へ替える（サーバーを入の設定で起動し直したのと同じ。
  世界の側には何も足さない。e35-elec-1222 と同じ形）

simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 世界: 実質 GDP・人口・物価指数・失業率・飢え・食べられた割合・実質の産出・停電・GDP の両側の差の一番大きい値
- 保守: 国と民営の施設に分けた手間（全部・頼んだ分・お金が足りず頼めなかった分・買えた分）、防いだ傷み、料金、値段 ÷ 賃金
- 賃金と料金: 事業所の一般の賃金 ÷ 島の平均、事業所の技術者の賃金 ÷ 島の技術者の平均、料金 ÷ 新しい事業所の定価
- 技術者を取り合う形（skilled）: 島ごとに 1 年おきの、技術者の賃金 ÷ 平均賃金、技術者の失業率、席に就いた技術者のうち
  事業所の割合。事業所が大半を雇う島で、技術者が余っても賃金が下がらなくなっていないかを見る（見直し #9834）
- 相場（事業所のほかの施設が技術者に払う賃金の平均）と比べた、事業所の技術者の賃金の散らばりと、赤字の事業所×ターン
- 売り手のいないターン（gaps。島ごとに、初めて売れた後）と、相場が大きく下がった・上がった後の 36 ターンに起きたこと（shifts。
  閉じた事業所・売り手のいないターン・料金 ÷ 新しい事業所の定価）
- 技術者の採用（crew・ended）: 事業所に新しく席に就いた技術者の数と、案 1（相場より高い事業所でも、新しく雇う人は相場の賃金で入る）を
  足したと見なした賃金。線が外れたときに、案 1 が効く形かを先に見る（見直し #10115）
- 事業所: 数・働き手・席・技術者、開いたターンと閉じたターンと差し押さえ（1 か所ずつ。life）
- 品薄（払えるのに買えなかった手間が 1 割以上）の島×ターンの、建て増しも新しい会社も起きないわけ（Entry）
- 公共事業費: 国の施設の保守に取り置いた額と、国の施設の直しの注文がお金の足りない分だけ削られた額（Works）
- 設備の割合（初めの値段で。3 ターンごと）: 国の施設・国の発電所・民営の施設
- 技術者: 失業率、賃金 ÷ 平均賃金、発電所・工場・事業所の、雇いたい技術者のうち雇えた割合
- 機械: 産出・市場で売れた量・値段 ÷ 初めの値段、設備の傷みと直し ÷ GDP
- 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py をそのまま）
- 途中から入の腕が入にするターンで切った崩れ（After。どの腕も同じターンで切る）と、ターンごとの記録 track（TRACK）
- 生の記録 <名前>.raw.jsonl.gz: 島×ターンの行（RAW の並び）。後から数え直すとき用

    python services_probe.py --arm off|on|mid --scenario plan --seed 5 --turns 500 --name ps3-on-full-plan-s5 [--flip 31]
"""

from __future__ import annotations

import bisect
import gzip
import json
import os
import statistics
import sys
from collections import deque
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from unmet_reference import Unmet  # noqa: E402

from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core import gate, ledger, measure, simulate  # noqa: E402
from hakoniwa_core.config import default_config_path, load_config  # noqa: E402
from hakoniwa_core.dates import world_calendar  # noqa: E402
from hakoniwa_core.defs import load_defs  # noqa: E402
from hakoniwa_core.economy import CONSTRUCTION, Payer, equipment, funds  # noqa: E402
from hakoniwa_core.economy import producer_services as ps  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.game import Game  # noqa: E402
from hakoniwa_core.modules import build_registry  # noqa: E402
from hakoniwa_core.modules import firms as firms_mod  # noqa: E402
from hakoniwa_core.modules import market as mk  # noqa: E402
from hakoniwa_core.state import OWNER_PRIVATE  # noqa: E402
from hakoniwa_core.turn import Engine  # noqa: E402

SWITCH = "producer_services.enabled"
GOOD, OFFICE = "business_services", "service_office"
# 入にするターン（--turns → このターンの計算から入。--flip で替えられる）。e35-elec-1222・switches-on3b-1222 と同じ
FLIP = {500: 301, 300: 151}
UNFED = 0.95
SHORT = 0.10  # 品薄: 払えるのに買えなかった手間の割合がこれ以上の島×ターン
WORN = 800  # 傷んだ施設: 設備の割合（1000 分の 1）がこれ未満
CONDITION_EVERY = 3  # 設備の割合を数えるターンの間隔
ZONES_EVERY = 12  # オフィス街のマスを数えるターンの間隔
LAST = 120  # 島ごとの終わりの窓（最後のターンまでのターン数）
SKILLED_EVERY = 12  # 技術者を取り合う形を残すターンの間隔
BACK, AHEAD = 12, 36  # 相場の動きを見る: このターン数だけ前と比べ、その後のこのターン数に起きたことを数える
FALL, RISE = 0.15, 0.30  # 相場 ÷ 平均賃金が、これ以上の割合で下がった・上がった
PAY_EDGES = (0.95, 1.05, 1.10, 1.20, 1.35)  # 事業所の技術者の賃金 ÷ 相場 の分け目（この値までが下の段）
DEAR = 1.10  # 相場より高い事業所: 技術者の賃金 ÷ 相場 がこれより大きい（線 engineer_pay の上の端と同じ）
JOBLESS = 0.20  # 失業率がこれを超えた島×ターンを、体制ごとに数える（平均が同じでも増えることがある。W-364 の測り）
ENTRIES = ("private_entry", "private_entry_small")  # 民営の参入のログ（small は FM-85 の小さい工場）
FAILURES = ("facility_closing", "facility_bankrupt")
WHO = ("state", "private")
KEYS = ("need", "asked", "unpaid", "hours", "paid")  # 施設ごとの保守の記録（手間は 1000 分の 1 人月）
# ターンごとの記録（track の 1 行）の並び。「平均」「中央値」は市場経済・混合経済の島
TRACK = (
    "real_gdp",  # 実質 GDP の合計（全部の島）
    "cpi",  # 物価指数の平均（全部の島）
    "population",
    "starved",
    "unemployment",  # 失業率の平均（全部の島）
    "engineer_unemployment",  # 技術者の失業率の平均
    "engineer_wage",  # 技術者の賃金 ÷ 平均賃金 の平均
    "offices",  # 建った事業所の数
    "office_islands",  # 建った事業所のある島の数
    "office_workers",
    "asked",  # 頼んだ手間（人月）
    "hours",  # 買えた手間（人月）
    "spared",  # 事業所のある島の、防いだ傷みの割合の平均
    "price_wage",  # 企業向けサービスの値段 ÷ 平均賃金 の中央値
    "entries",  # 民営の参入の全部（建て増しは入れない）
    "failures",  # 倒産と撤退の全部
    "machinery",  # 機械の産出
    "machinery_price",  # 機械の値段 ÷ 初めの値段 の中央値
    "repair_gdp",  # 設備の直し ÷ GDP の平均
    "condition_state",  # 国の施設の設備の割合の平均（全部の島。CONDITION_EVERY ターンごと。ほかは None）
)
# 生の記録の 1 行の並び（島×ターン）
RAW = (
    "t",
    "island",
    "regime",
    "people",
    "real_gdp",
    "cpi",
    "unemployment",
    "fed",
    "starved",
    "wage",
    "engineer_wage",
    "engineer_unemployment",
    "engineers",
    "wear",
    "repair",
    "gdp",
    "gdp_gap",
    "spared",
    "spared_share",
    "price",
    "volume",
    "demand",
    "supply",
    "unused",
    *(f"{w}_{k}" for w in WHO for k in KEYS),
    "offices",
    "offices_private",
    "office_workers",
    "office_wanted",
    "office_seats",
    "office_engineers",
    "office_sites",
    "why",
    "works_before",
    "works_upkeep",
    "works_repair",
    "works_cut",
    "works_cut_worn",
    "condition_state",
    "condition_power",
    "condition_private",
    "machinery_made",
    "machinery_sold",
    "machinery_price",
    "power_short",
    "office_pay",
    "office_engineer_pay",
    "office_quote",
    "going",  # 技術者の相場（事業所のほかの施設の平均。なければ 0）
    "office_red",  # 赤字の民営の事業所の数
    "office_void",  # 働き手はいるのに技術者のいない事業所の数
    "office_joined",  # このターンに事業所の席に新しく就いた技術者（事業所ごとに、前のターンより増えた分の和）
    "office_alt_pay",  # 案 1 を足したと見なした事業所の技術者の賃金 ÷ 島の技術者の平均
)


def set_switch(raw: dict, path: str, value: bool) -> None:
    """game.yaml の値を 1 つ替える。名前が無いか型が違えば止める（書き間違いのまま回さない）。"""
    *keys, last = path.split(".")
    d = raw
    for k in keys:
        d = d[k]
    if not isinstance(d.get(last), bool):
        raise KeyError(path)
    d[last] = value


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def middle(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def regime_of(island: Any) -> str:
    return str(island.regime.get("economy", ""))


def after_shifts(course: dict[int, dict], life: dict) -> tuple[dict[str, list], list[list]]:
    """島ごとの、初めて売れた後の売り手のいないターンと、相場が大きく動いた後の AHEAD ターンに起きたこと。

    course は 島 → ターン → (売りに出た人月, 頼んだ手間, 相場 ÷ 平均賃金, 料金 ÷ 新しい事業所の定価)。
    gaps は 島 → [初めて売れたターン, その後のターン数, うち売り手のいないターン, うち頼む手間のあったターン]。
    shifts の 1 行は [fall か rise, 島, ターン, 前の比, 今の比, その時の事業所の数, うち閉じたか差し押さえられた数, 見たターン数,
    うち売り手のいないターン, 料金 ÷ 定価 の一番低い値, 一番高い値]。見つけた後の AHEAD ターンは同じ向きの次を探さず、
    記録の終わりまで AHEAD ターンないときは数えない。"""
    gaps: dict[str, list] = {}
    shifts: list[list] = []
    moves = (("fall", lambda a, b: b <= a * (1 - FALL)), ("rise", lambda a, b: b >= a * (1 + RISE)))
    for i, seen in sorted(course.items()):
        first = next((t for t in sorted(seen) if seen[t][0] > 0), None)
        if first is None:
            continue
        since = [t for t in sorted(seen) if t > first]
        dry = [t for t in since if seen[t][0] <= 0]
        gaps[str(i)] = [first, len(since), len(dry), sum(seen[t][1] > 0 for t in dry)]
        mine = [x for x in life.values() if x[0] == i]
        for kind, moved in moves:
            wait = 0
            for t in since:
                if t < wait or t - BACK not in seen or t + AHEAD > max(seen):
                    continue
                before, now = seen[t - BACK][2], seen[t][2]
                if not before or not now or not moved(before, now):
                    continue
                wait = t + AHEAD
                there = [x for x in mine if x[3] <= t and all(at is None or at > t for at in x[4:])]
                gone = sum(any(at is not None and at <= t + AHEAD for at in x[4:]) for x in there)
                then = [seen[u] for u in range(t + 1, t + AHEAD + 1) if u in seen]
                fees = [round(x[3], 3) for x in then if x[3]]
                shifts.append(
                    [kind, i, t, round(before, 3), round(now, 3), len(there), gone, len(then), sum(x[0] <= 0 for x in then)]
                    + [min(fees, default=None), max(fees, default=None)]
                )
    return gaps, shifts


class Crew:
    """事業所 1 か所の技術者の出入りと、案 1（相場より高い事業所でも、新しく雇う人は相場の賃金で入る）を足したと見なした賃金。

    見なした賃金 pay は、相場より高ければ、新しく席に就いた人の分だけ相場へ近づく。低ければ、今の決まりと同じく 1 ターンの上限
    までの速さで相場へ上がる。今の賃金より高くも、一般の賃金より低くもしない。ほかの施設や料金への跳ね返りは数えない（目安）。"""

    def __init__(self, pay: float) -> None:
        self.seated, self.pay = 0, float(pay)
        self.last: deque = deque(maxlen=AHEAD)  # 直近の [技術者, 新しく就いた人, 今の賃金 ÷ 相場, 見なした賃金 ÷ 相場]

    def turn(self, seated: int, pay: int, going: int, wage: int, top: float) -> int:
        """このターンの技術者の数・賃金・相場（なければ 0）・一般の賃金・1 ターンの上げ幅の上限から、新しく就いた人の数を返す。"""
        joined = max(0, seated - self.seated)
        if not going:
            self.pay = pay
        elif self.pay < going:
            self.pay = min(going, self.pay * (1 + top))
        elif seated:
            self.pay += (going - self.pay) * joined / seated
        self.pay = max(min(self.pay, pay), wage)
        self.seated = seated
        if going and seated:
            self.last.append((seated, joined, pay / going, self.pay / going))
        return joined

    def before(self) -> list:
        """直近の AHEAD ターンの [見たターン数, 技術者の平均, 新しく就いた人の和, 今の賃金 ÷ 相場 の平均, 見なした賃金 ÷ 相場 の平均]。"""
        if not self.last:
            return [0, 0, 0, None, None]
        n, (seated, joined, now, alt) = len(self.last), map(sum, zip(*self.last))
        return [n, round(seated / n, 1), joined, round(now / n, 3), round(alt / n, 3)]


class Running:
    """simulate に渡す、動いているゲーム。mid の腕では、途中で中身を入の物へ丸ごと替える。"""

    def __init__(self, game: Game) -> None:
        self.game = game

    config = property(lambda self: self.game.config)
    defs = property(lambda self: self.game.defs)
    registry = property(lambda self: self.game.registry)
    engine = property(lambda self: self.game.engine)
    calendar = property(lambda self: self.game.calendar)


def remember(cls: type, seen: list) -> None:
    """simulate の中で作られる記録の係（Recorder・Measure）を seen に入れておく（mid で定義を替えるため）。"""
    original = cls.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    cls.__init__ = init


class After:
    """途中から入の腕が入にするターン start で切った崩れの数え（どの腕も同じターンで切る。読むだけ。数え方は
    switches-on3b-1222・e35-elec-1222 の After と同じ）。全期間の合計では、入にする前の共通の期間で悪くなった分が薄まる
    （崩れは島×種類ごとに 1 回しか数えないので、前に当たった島で後から悪くなった分も見えない）。"""

    def __init__(self, start: int) -> None:
        self.start = start
        self.seen: set[tuple[int, str]] = set()
        self.out: dict = {
            "start": start,
            "hits": {},  # 崩れの種類 → start から後に当たった島の数（前に当たった島も数える）
            "hit_turns": {},  # 崩れの種類 → 当たった島×ターン
            "goods": {},  # "品切れか取引の止まり|財" → 当たった島×ターン（全期間）
        }

    def install(self) -> None:
        me, out = self, self.out
        original = gate.Watch.hit

        def hit(watch, kind, turn, what="", since=None):
            again = kind in watch.hits and watch.hits[kind].last == turn
            original(watch, kind, turn, what, since)
            if kind in ("stockout", "no_trade"):
                add(out["goods"], f"{kind}|{what}", 1)
            if turn >= me.start and not again:
                add(out["hit_turns"], kind, 1)
                if (id(watch), kind) not in me.seen:
                    me.seen.add((id(watch), kind))
                    add(out["hits"], kind, 1)

        gate.Watch.hit = hit


class Works:
    """公共事業費: 国の施設の保守に取り置いた額と、国の施設の直しの注文が、お金の足りない分だけ削られた額（島ごと、
    1 ターン分）。取り置きと注文の計算はそのまま呼び、前後の残りを読むだけ。"""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, int]] = {}
        self.inside = False
        self.f: Any = None

    def row(self, island: Any) -> dict[str, int]:
        return self.rows.setdefault(island.id, dict.fromkeys(("before", "upkeep", "repair", "cut", "cut_worn", "cut_n"), 0))

    def install(self) -> None:
        me, market = self, mk.Market
        payer_state = Payer(ledger.GOV, CONSTRUCTION)
        upkeep, repair = market._upkeep_orders, market._repair_orders
        limit_of, afford = market._repair_limit, market._afford

        def upkeep_orders(self, island, *rest):
            row = me.row(island)
            row["before"] = funds.available(island, payer_state)
            upkeep(self, island, *rest)
            row["upkeep"] = row["before"] - funds.available(island, payer_state)

        def repair_orders(self, *args):
            me.inside = True
            try:
                repair(self, *args)
            finally:
                me.inside, me.f = False, None

        def repair_limit(island, ctx, f, *rest):
            me.f = f
            return limit_of(island, ctx, f, *rest)

        def afforded(island, payer, plan, freight, tax, cap=None):
            out = afford(island, payer, plan, freight, tax, cap)
            if me.inside and payer == payer_state:
                wanted, kept = (sum(mk.gross_cost(lim, qty, freight, tax) for qty, lim in p.values()) for p in (plan, out))
                row = me.row(island)
                row["repair"] += wanted
                if kept < wanted * 0.999:  # 切り捨ての端数は削られたと数えない
                    row["cut"] += wanted - kept
                    if equipment.condition(me.f) < WORN:
                        row["cut_worn"] += wanted - kept
                        row["cut_n"] += 1
            return out

        market._upkeep_orders, market._repair_orders = upkeep_orders, repair_orders
        market._repair_limit = staticmethod(repair_limit)
        market._afford = staticmethod(afforded)


class Entry:
    """事業所の建て増しと新しい会社の、そのターンの結果（島ごと）: 売れる見込みの割合と、建った・止まったわけ。"""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.now: dict[str, Any] | None = None
        self.mode = ""

    def install(self) -> None:
        me, cls = self, firms_mod.EntryExit
        enter, invest, build, fill = cls._try_enter, cls._invest, cls._build, cls._fill

        def looking(island, mode, call):
            me.now = me.rows.setdefault(island.id, {"fill": 0.0, "enter": [], "grow": [], "why": []})
            me.mode = mode
            try:
                return call()
            finally:
                me.now, me.mode = None, ""

        def try_enter(self, island, ctx, blocks, shops=None):
            out = looking(island, "enter", lambda: enter(self, island, ctx, blocks, shops))
            me.rows[island.id]["why"] += [b[2] for b in blocks if b[1] == OFFICE]
            return out

        def invested(self, island, ctx, offices=False):
            return looking(island, "grow", lambda: invest(self, island, ctx, offices))

        def built(self, island, ctx, kind, *args, **kwargs):
            out = build(self, island, ctx, kind, *args, **kwargs)
            if kind == OFFICE and me.now is not None:
                me.now[me.mode].append("built" if out is None else out[0])
            return out

        def filled(recipe, *args, **kwargs):
            out = fill(recipe, *args, **kwargs)
            if me.now is not None and GOOD in recipe["outputs"]:
                me.now["fill"] = max(me.now["fill"], out)
            return out

        cls._try_enter, cls._invest, cls._build = try_enter, invested, built
        cls._fill = staticmethod(filled)

    def why(self, island: Any, offices: list, sites: int, seats: int) -> str:
        """品薄の島で、このターンに力が増えなかったわけ（増え始めていれば built・coming）。"""
        row = self.rows.get(island.id) or {"fill": 0.0, "enter": [], "grow": [], "why": []}
        if "built" in row["enter"] or "built" in row["grow"]:
            return "built"
        if sites:
            return "coming"  # 工事中
        workers = sum(f.workers for f in offices)
        if offices and sum(f.economy.get("wanted", 0) for f in offices) > workers * 1.05:
            return "staff"  # 今の事業所が雇いたい人数を集められない
        if offices and workers < seats * 0.95:
            return "ramping"  # 今の事業所に空いた席があり、見込みに合わせて増やしている途中
        if row["why"]:
            return "enter:" + row["why"][0]
        if row["grow"]:
            return "grow:" + row["grow"][0]
        return "outranked" if row["fill"] > 0 else "no_signal"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    early, rest = take(rest, "--flip")
    turns_arg, _ = take(rest, "--turns")
    turns_all = int(turns_arg or 0)
    if arm not in ("off", "on", "mid") or not name or not turns_all:
        raise SystemExit("--arm off|on|mid と --name と --turns が要る")
    start = int(early) if early else FLIP.get(turns_all, 0)
    if start < 2:
        raise SystemExit("--turns は 500 か 300（ほかのときは --flip が要る）")
    flip = start if arm == "mid" else None

    def segment(t: int) -> str:
        """期間: 建国の後の 60 ターン・入にするまで・入にした後の 60 ターン・その後（どの腕も同じ切り方）。"""
        return "s1" if t <= min(60, start - 1) else "s2" if t < start else "s3" if t < start + 60 else "s4"

    out: dict[str, Any] = {
        "arm": arm,
        "start": start,  # どの腕も、期間をこのターンで切る（mid が入にするターン）
        "flipped": None,  # mid の腕で、実際に入の物へ替えた後の最初のターン
        "switch": None,  # 最後のターンの計算が読んだ producer_services.enabled
        "args": rest,
        "turns": 0,
        "gap_max": 0.0,  # GDP の両側の差の絶対値の一番大きい値
        "sum": {},  # "名前|体制|期間" → 島×ターンの和（体制は planned か other）
        "logs": {},  # "ログの種類|体制|期間" → 数
        "life": [],  # 事業所 1 か所ずつ: [島, 番号, 持ち主, 開いた, 差し押さえ, 閉じた]（ターン。なければ None）
        "ended": [],  # 閉じ始めたか倒れた事業所: [島, 番号, 持ち主, ターン, ログの種類, *Crew.before()]
        "islands": {},  # 島 → 窓（pre・end）→ 数の和
        "gaps": {},  # 売り手のいないターン（after_shifts）
        "shifts": [],  # 相場が大きく動いた後に起きたこと（after_shifts）
        "skilled": {},  # 島 → SKILLED_EVERY ターンおきの [ターン, 技術者の賃金 ÷ 平均賃金, 技術者の失業率, 事業所の割合]
        "why": {},  # "わけ|期間" → 品薄の島×ターン（市場経済・混合経済）
        "track_names": list(TRACK),
        "track": [],
        "real_gdp": 0.0,  # 最後の 50 ターンの平均
        "population": 0,
        "cpi_mean": 0.0,
        "starved": 0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    life: dict[tuple[int, int], list] = {}
    course: dict[int, dict[int, tuple]] = {}  # 島 → ターン → after_shifts で使う数（市場経済・混合経済の月だけ）
    spots: dict[tuple[int, int, int], tuple[int, int]] = {}  # (島, x, y) → life の鍵
    crews: dict[tuple[int, int], Crew] = {}  # life の鍵 → 技術者の出入り
    unmet, after, works, entry = Unmet(mk), After(start), Works(), Entry()
    for part in (unmet, after, works, entry):
        part.install()
    watchers: list = []
    if flip is not None:
        for cls in (gate.Recorder, measure.Measure):
            remember(cls, watchers)
    raw = gzip.open(f"{name}.raw.jsonl.gz", "wt", encoding="utf-8", compresslevel=6)
    raw.write(json.dumps(RAW) + "\n")

    def build(path, on: bool) -> Game:
        # 新しい財と施設は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        set_switch(config.raw, SWITCH, on)
        defs = load_defs(config)
        registry = build_registry(defs)
        assert (OFFICE in defs.facilities) == on and ps.enabled(config) == on
        return Game(
            config=config, defs=defs, registry=registry, engine=Engine(defs, config, registry), calendar=world_calendar(config)
        )

    later: dict[str, Any] = {}  # mid の腕で使う、動いているゲームと入のゲーム

    def load_game(path=None):
        running = Running(build(path, arm == "on"))
        count(running.game)
        if flip is not None:
            later.update(running=running, on=build(path, True))
            count(later["on"])
        return running

    def switch(world) -> None:
        """mid の腕: 次のターンから入。設定・定義・計算を丸ごと入の物へ替え、記録の係の定義も替える。
        初めの値段（記録の重み）は切のときの値のままで、企業向けサービスの分だけ足す。"""
        game = later["on"]
        later["running"].game = game
        out["flipped"] = world.turn + 1
        fresh = {i.id: initial_prices(game.defs, game.config, i.resources) for i in world.islands.values()}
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
                w.labor_goods.add(GOOD)

    def count(game: Game) -> None:
        """game の run_turn を、数える物で包む。"""
        config, defs = game.config, game.defs
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        category = {k: d.get("category") for k, d in defs.facilities.items()}
        run = game.engine.run_turn

        def run_turn(world):
            unmet.new_turn()
            works.rows.clear()
            entry.rows.clear()
            report = run(world)
            t = world.turn
            seg = segment(t)
            out["turns"] += 1
            out["switch"] = ps.enabled(config)
            row = dict.fromkeys(TRACK, 0.0)
            means: dict[str, list[float]] = {
                k: []
                for k in (
                    "cpi",
                    "unemployment",
                    "engineer_unemployment",
                    "engineer_wage",
                    "spared",
                    "price_wage",
                    "machinery_price",
                    "repair_gdp",
                    "condition_state",
                )
            }
            alive: set[tuple[int, int]] = set()
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                one(island, t, seg, row, means, alive)
            for key, rec in life.items():
                if key not in alive and rec[5] is None:
                    rec[5] = t
            gdp_history.append(row["real_gdp"])
            for k, values in means.items():
                row[k] = (middle if k in ("price_wage", "machinery_price") else mean)(values)
            out["real_gdp"] = statistics.fmean(gdp_history[-50:])
            out["population"], out["cpi_mean"] = int(row["population"]), row["cpi"] or 0.0
            out["track"].append([round(v, 4) if isinstance(v, float) else v for v in row.values()])
            if flip is not None and t + 1 == flip:
                switch(world)
            return report

        def conditions(island, start0) -> dict[str, float | None]:
            """設備の割合（初めの値段で数えた、今の残り ÷ 新品）: 国の施設・国の発電所・民営の施設。"""
            have, full = dict.fromkeys(("state", "power", "private"), 0), dict.fromkeys(("state", "power", "private"), 0)
            for f in island.facilities:
                if not equipment.has_equipment(defs, config, f):
                    continue
                held = equipment.value(equipment.holdings(defs, f), start0)
                new = equipment.value(equipment.kit_of(defs, f), start0)
                sides = ["private"] if f.owner == OWNER_PRIVATE else ["state"]
                if sides == ["state"] and category[f.kind] == "power":
                    sides.append("power")
                for side in sides:
                    have[side] += held
                    full[side] += new
            return {k: have[k] / full[k] if full[k] else None for k in have}

        def office_pays(island, offices, wage, pay, price, t) -> dict[str, float | None]:
            """事業所の賃金 ÷ 島の平均（一般と技術者）と、料金 ÷ 新しい事業所が付ける定価。"""
            sums = {"office_pay": [0, 0], "office_engineer_pay": [0, 0]}
            for f in offices:
                skilled = f.economy.get("engineers", 0)
                for k, n, rate in (
                    ("office_pay", f.workers - skilled, f.economy.get("wage", 0)),
                    ("office_engineer_pay", skilled, f.economy.get("engineer_wage", 0)),
                ):
                    sums[k][0] += n * rate
                    sums[k][1] += n
            level = {"office_pay": wage, "office_engineer_pay": pay}
            rows: dict[str, float | None] = {k: got / n / level[k] if n and level[k] else None for k, (got, n) in sums.items()}
            quote = ps.standing_quote(island, defs, config, t) if offices else 0
            rows["office_quote"] = price / quote if quote and price else None
            return rows

        def one(island, t, seg, row, means, alive) -> None:
            """1 つの島の 1 ターン分を数える。"""
            i, s, regime = island.id, island.stats, regime_of(island)
            grp = "planned" if regime == "planned" else "other"
            key = f"{grp}|{seg}"

            def put(what: str, value: float) -> None:
                add(out["sum"], f"{what}|{key}", value)

            if i not in prices0:
                prices0[i] = initial_prices(defs, config, island.resources)
            start0 = prices0[i]
            unmet.island(island, key, start0, food_goods)
            cpi, gdp = float(s.get("cpi", 0) or 0), float(s.get("gdp", 0) or 0)
            real = gdp * 100.0 / cpi if cpi else 0.0
            people = sum(tile.population for tile in island.tiles)
            fed, starved = s.get("food.ratio"), int(s.get("population.starved", 0) or 0)
            wage = float(s.get("wage.average", 0) or 0)
            gap = float(s.get("gdp.gap", 0) or 0)
            out["gap_max"] = max(out["gap_max"], abs(gap))
            out["starved"] += starved
            put("n", 1)
            put("unemployment", float(s.get("unemployment", 0) or 0))
            put(f"n_{regime}", 1)
            put(f"jobless_{regime}", int(float(s.get("unemployment", 0) or 0) > JOBLESS))
            put("real_gdp", real)
            put("real_output", gate.real_output(s, start0))
            put("starved", starved)
            put("underfed", int(fed is not None and fed < UNFED))
            put("power_short", float(s.get("power.shortage", 0) or 0))
            row["real_gdp"] += real
            row["population"] += people
            row["starved"] += starved
            means["unemployment"].append(float(s.get("unemployment", 0) or 0))
            if cpi:
                means["cpi"].append(cpi)
            # 技術者
            idle, pay = float(s.get("engineers.unemployment", 0) or 0), float(s.get("engineers.wage", 0) or 0)
            put("engineer_unemployment", idle)
            put("engineer_wage", pay / wage if wage else 0.0)
            seats: dict[str, list[int]] = {"power": [0, 0], "industry": [0, 0], "office": [0, 0]}
            offices, sites = [], 0
            for f in island.facilities:
                if f.kind == OFFICE:
                    if f.built:
                        offices.append(f)
                        sites += bool(fac.pending_expansions(island, f))
                    else:
                        sites += 1
                side = "office" if f.kind == OFFICE else category.get(f.kind)
                if side in seats and f.built:
                    seats[side][0] += f.economy.get("engineers_wanted", 0)
                    seats[side][1] += f.economy.get("engineers", 0)
            for side, (wanted, got) in seats.items():
                put(f"{side}_engineers_wanted", wanted)
                put(f"{side}_engineers", min(wanted, got))
            seated = float(s.get("engineers.seated", 0) or 0)
            if t % SKILLED_EVERY == 0 and grp == "other" and wage and seated > 0:
                part = seats["office"][1] / seated
                out["skilled"].setdefault(str(i), []).append([t, round(pay / wage, 3), round(idle, 3), round(part, 3)])
            # 保守
            owners = {f.id: "private" if f.owner == OWNER_PRIVATE else "state" for f in island.facilities}
            care = {w: dict.fromkeys(KEYS, 0) for w in WHO}
            for fid, e in island.scratch.get(ps.BOUGHT, {}).items():
                for k in KEYS:
                    care[owners.get(fid, "state")][k] += e[k]
            total = {k: sum(care[w][k] for w in WHO) for k in KEYS}
            for w in WHO:
                for k in KEYS[:-1]:
                    put(f"{w}_{k}", care[w][k])
                if care[w]["need"]:
                    put(f"{w}_n", 1)  # 手間のある島×ターンと、買えた割合（島の大きさで重みを付けない）
                    put(f"{w}_got", care[w]["hours"] / care[w]["need"])
            share = float(s.get("upkeep.share", 0) or 0)
            spared, wear = float(s.get("upkeep.spared", 0) or 0), float(s.get("equipment.wear", 0) or 0)
            repair = float(s.get("equipment.repair", 0) or 0)
            if gdp > 0:
                for k, v in (("wear", wear), ("repair", repair), ("fee", total["paid"]), ("spared", spared)):
                    put(f"{k}_gdp", v / gdp)
                if grp == "other":
                    means["repair_gdp"].append(repair / gdp)
            market = next((m for m in island.markets if m.good == GOOD), None)
            price = market.price if market is not None else 0
            # 事業所
            workers = sum(f.workers for f in offices)
            wanted_staff = sum(f.economy.get("wanted", 0) for f in offices)
            full = sum(fac.workers_of(defs, f) for f in offices)
            payable = total["asked"] - total["unpaid"]
            short = payable > 0 and payable - total["hours"] >= SHORT * payable
            reason = entry.why(island, offices, sites, full) if short and grp == "other" else ""
            if grp == "other":
                put("payable", int(payable > 0))
                put("short", int(short))
                if short:
                    add(out["why"], f"{reason}|{seg}", 1)
                means["engineer_unemployment"].append(idle)
                if wage:
                    means["engineer_wage"].append(pay / wage)
                    if price:
                        means["price_wage"].append(price / wage)
            # 相場は段の記録（island.scratch）から数えるので、計算の終わった直後だけ読める。切では 0
            going = ps.elsewhere_pay(island)
            own = [f for f in offices if f.owner == OWNER_PRIVATE]
            red = sum(f.economy.get("loss_streak", 0) > 0 for f in own)
            void = sum(f.workers > 0 and not f.economy.get("engineers") for f in offices)
            put("office_own", len(own))
            put("office_red", red)
            put("office_void", void)
            for f in offices:
                if going and f.economy.get("engineers"):
                    put(f"office_level_{bisect.bisect_left(PAY_EDGES, f.economy['engineer_wage'] / going)}", 1)
            pays = office_pays(island, offices, wage, pay, price, t)
            joined, alt = 0, 0.0
            for f in offices:
                skilled, rate = f.economy.get("engineers", 0), f.economy.get("engineer_wage", 0)
                crew = crews.setdefault((i, f.id), Crew(rate))
                new = crew.turn(skilled, rate, going, f.economy.get("wage", 0), config.get("labor.max_raise"))
                joined += new
                alt += skilled * crew.pay
                put("crew", skilled)
                put("crew_joined", new)
                if going and rate > going * DEAR:
                    put("dear_crew", skilled)
                    put("dear_joined", new)
            staff = sum(f.economy.get("engineers", 0) for f in offices)
            alt_pay = alt / staff / pay if staff and pay else None
            if alt_pay is not None:
                put("office_alt_pay", alt_pay)
                put("office_alt_pay_n", 1)
            if grp == "other":
                supply = market.supply if market is not None else 0
                level = going / wage if wage else 0.0
                course.setdefault(i, {})[t] = (supply, total["asked"], level, pays["office_quote"])
            for k, v in pays.items():
                if v is not None:
                    put(k, v)
                    put(f"{k}_n", 1)
            if offices:
                put("office_n", 1)
                put("offices", len(offices))
                put("office_workers", workers)
                put("office_seats", full)
                put("office_spared", share)
                put("office_price", price / wage if wage else 0.0)
                put("unused", float(s.get("producer_services.unused", 0) or 0))
                put("made", float(s.get(f"production.{GOOD}", 0) or 0))
                means["spared"].append(share)
                row["office_islands"] += 1
            row["offices"] += len(offices)
            row["office_workers"] += workers
            row["asked"] += total["asked"] / 1000
            row["hours"] += total["hours"] / 1000
            for f in offices:
                k = (i, f.id)
                alive.add(k)
                if k not in life:
                    owner = "private" if f.owner == OWNER_PRIVATE else "state"
                    life[k] = [i, f.id, owner, t, None, None]
                    out["life"].append(life[k])
                spots[(i, f.x, f.y)] = k
            for e in island.log:
                if e.kind in ENTRIES:
                    row["entries"] += 1
                    add(out["logs"], f"{e.kind}|{key}", 1)
                    if (e.args or {}).get("facility") == OFFICE:
                        add(out["logs"], f"office_entry|{key}", 1)
                elif e.kind in FAILURES:
                    row["failures"] += 1
                    add(out["logs"], f"{e.kind}|{key}", 1)
                    args = e.args or {}
                    if args.get("facility") == OFFICE:
                        add(out["logs"], f"office_{e.kind}|{key}", 1)
                        where = spots.get((i, args.get("x"), args.get("y")))
                        if where in crews:
                            out["ended"].append([*where, life[where][2], t, e.kind, *crews[where].before()])
                    if args.get("facility") == OFFICE and e.kind == "facility_bankrupt":
                        found = life.get(spots.get((i, args.get("x"), args.get("y")), (0, 0)))
                        if found is not None and found[4] is None:
                            found[4] = t
            grown = (entry.rows.get(i) or {}).get("grow", [])
            put("office_grown", grown.count("built"))
            for why in grown:
                if why != "built":
                    add(out["logs"], f"grow_{why}|{key}", 1)
            # 公共事業費と、国の施設の直し
            w = works.rows.get(i) or works.row(island)
            if w["repair"] > 0:
                put("works_n", 1)  # 国の施設の直しを頼みたい島×ターン
                put("works_cut_n", int(w["cut"] > 0))
                put("works_cut", w["cut"] / w["repair"])
                put("works_pushed", min(w["cut"], w["upkeep"]) / w["repair"])  # 保守を先にしたせいで足りない分の上限
                put("works_pushed_n", int(w["cut"] > 0 and w["upkeep"] > 0))
            put("works_cut_worn", w["cut_n"])  # 傷んだ国の施設（設備の割合が WORN 未満）の、直しが削られた施設×ターン
            spent = float(s.get("spent.construction", 0) or 0)
            if spent > 0:
                put("works_spent_n", 1)
                put("works_upkeep", care["state"]["paid"] / spent)
            # 設備の割合
            cond: dict[str, float | None] = {}
            if t % CONDITION_EVERY == 0:
                cond = conditions(island, start0)
                for side, v in cond.items():
                    if v is not None:
                        put(f"condition_{side}", v)
                        put(f"condition_{side}_n", 1)
                if cond["state"] is not None:
                    means["condition_state"].append(cond["state"])
            # 機械
            sold = next((m for m in island.markets if m.good == "machinery"), None)
            made = float(s.get("production.machinery", 0) or 0)
            put("machinery_made", made)
            row["machinery"] += made
            dear = 0.0
            if sold is not None and start0.get("machinery"):
                dear = sold.price / start0["machinery"]
                put("machinery_sold", sold.volume / 1000)
                if grp == "other":
                    means["machinery_price"].append(dear)
            if t % ZONES_EVERY == 0:
                taken = island.facilities_by_tile()
                zoned = [(x.x, x.y) for x in island.tiles if x.zone == "office"]
                put("zone_n", 1)
                put("zone_office", len(zoned))
                put("zone_empty", sum(p not in taken for p in zoned))
            # 島ごとの窓
            window = "end" if t > turns_all - LAST else "pre" if start - 60 <= t < start else None
            if window is not None and grp == "other":
                acc = out["islands"].setdefault(str(i), {}).setdefault(window, {"why": {}, "regime": regime})
                for k, v in (
                    ("n", 1),
                    ("office_n", int(bool(offices))),
                    ("offices", len(offices)),
                    ("workers", workers),
                    ("seats", full),
                    ("spared", share),
                    ("price_wage", price / wage if wage else 0.0),
                    ("people", people),
                    ("short", int(short)),
                    *((k2, v2 or 0.0) for k2, v2 in pays.items()),
                    *((f"{who}_{k2}", care[who][k2]) for who in WHO for k2 in KEYS[:-1]),
                ):
                    add(acc, k, v)
                if short:
                    add(acc["why"], reason, 1)
            values = [
                t,
                i,
                regime,
                people,
                round(real),
                round(cpi, 2),
                round(float(s.get("unemployment", 0) or 0), 4),
                fed,
                starved,
                wage,
                pay,
                round(idle, 4),
                s.get("engineers", 0),
                wear,
                repair,
                gdp,
                gap,
                spared,
                share,
                price,
                *((market.volume, market.demand, market.supply) if market is not None else (0, 0, 0)),
                s.get("producer_services.unused", 0),
                *(care[who][k] for who in WHO for k in KEYS),
                len(offices),
                sum(f.owner == OWNER_PRIVATE for f in offices),
                workers,
                wanted_staff,
                full,
                staff,
                sites,
                reason,
                w["before"],
                w["upkeep"],
                w["repair"],
                w["cut"],
                w["cut_worn"],
                *(None if cond.get(k) is None else round(cond[k], 4) for k in ("state", "power", "private")),
                made,
                sold.volume if sold is not None else 0,
                round(dear, 3),
                round(float(s.get("power.shortage", 0) or 0), 4),
                *(None if v is None else round(v, 4) for v in pays.values()),
                going,
                red,
                void,
                joined,
                None if alt_pay is None else round(alt_pay, 4),
            ]
            assert len(values) == len(RAW)
            raw.write(json.dumps(values, ensure_ascii=False, separators=(",", ":")) + "\n")

        game.engine.run_turn = run_turn

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    raw.close()
    out.update(unmet.out)
    out["after"] = after.out
    out["gaps"], out["shifts"] = after_shifts(course, life)
    with open(f"{name}.ps3.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, "ターン", out["turns"], "入になったターン", out["flipped"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{end}") for end in (".json", ".ps3.json", ".raw.jsonl.gz")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
