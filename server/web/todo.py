"""ホームの「今月すべきこと」（UI-76・UI-77）。持ち主にだけ出す。

島の画面・国の要約にもとからある値（「注意」・最初の 1 年の「次にすること」・止まった施設・
燃料が足りず手作業の農場・二国間契約と条件の変更の申し込み・入札・品不足・失業率・銀行の破綻・
条約の提案・貿易圏）を、急ぐ順の 1 本の並びにまとめる。
新しい計算や先の見込みは入れない。各行は短い文と、打てる手のある所へのリンク（url・link_text）を持つ。

急ぐ順は ORDER の 1 か所で決める（上ほど急ぐ）。

1. 初めの更新の前（次にすること）
2. 飢えている層・食料の不足・飢えの前の合図（食べ物の輸入への頼り方・外貨の残り・作る量の落ち）
3. 戦争・停戦、体制の選び直し待ち
4. 破綻した銀行の処理待ち、条約の返事待ち、申し込まれた契約、契約の条件の変更の申し込み
5. 電力の不足、家計が電気料金を払えない、止まった施設、続く品不足と輸入の案内、
   このターンの品不足の財、失業の急な増え
6. 政情・混乱期間・燃料・燃料が足りず手作業の農場・売りに出した施設・赤字の施設・補助金の予算
   （UI-115）・海外の商人・国債の利回りの上限・休止の間の条約
7. 貿易圏への加盟の申し込み（代表のとき）、札を入れられる入札、最初の 1 年の手順（工業団地・
   民営の参入・命令の列）
8. どの貿易圏にも入っていない、未読の公電・掲示板の返信

次のターンに満期の国債（注意の bonds_due）は出さない: 足りない分は国債の段が自動で借り換え、
売れ残りも中央銀行が買い支えるので、遊ぶ人の打つ手がない（毎月 1 行目近くに出て読み飛ばされて
いた。倭国さん、掲示板 #34/16、2026-12-05）。島の画面の「注意」には残す。

同じことを言う行は 1 つにする。止まった施設・条約の提案は 1 件ずつの行が「注意」の件数の文に代わり、
「次にすること」の行は同じ種類の「注意」に代わる（次にすることには見る所の説明があるため）。
このターンに品不足の財が全部「品不足が続いています」の行にあれば、品不足の財の名前を並べる行は
出さない。その行の後には、買いたかった量に売りが足りなかった割合の大きい財を UNMET_ROWS 件まで
1 件ずつ、作る施設の名前と一緒に出す（unmet_good。「市場を見る」だけでは何を建てればよいか
分からなかった。2026-12-06 Steam 版の通しの試しから、ブラウザ版にも）。品不足は手引きの数え方で、
売りが残っていて指値が届かずに買えなかっただけの財は出さない（UI-133）。返事や処理の命令をもう
命令の列に入れた契約・条件の変更・条約・銀行・入札と、国庫直轄に変える命令を入れた農場は出さない。
1 件ずつの行は CAP 件までにし、残りは「ほか N 件」の 1 行で一覧へつなぐ。札を入れられる入札は 1 行に
まとめ、品目の名前を TENDER_GOODS まで添える（燃料の農場・条件の変更・入札の行は掲示板 t/25 #133、
倭国さん、2026-12-19）。

UI-77 の「大事だがめったに使わない」物は、もとの値が要ると言っているときだけ出す: 首都が落ちて体制の
選び直しを待っているとき（military の reselect と同じ値）、代表をしている貿易圏に加盟の申し込みが
あるとき、どの貿易圏にも入っておらず入れる圏があるとき。

貿易の画面の概要の「いますべきこと」（W-247 (6)）は、この並びのうち貿易の種類（TRADE_KINDS）の行を
出す（trade_rows）。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core import facilities as fac
from hakoniwa_core.naming import facility_name
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY, OWNER_STATE
from hakoniwa_core.trade import port_of, started, tradable_goods
from hakoniwa_core.trade.contracts import KEEP_ENDED
from hakoniwa_core.trade.tenders import CLAIM_TURNS
from hakoniwa_core.trade.tenders import OPEN as TENDER_OPEN
from server.game import get_game
from server.web import display, shortage_advice, trade
from server.world import models as m
from server.world.repository import facility_from_row

CAP = 5  # 1 件ずつの行（止まった施設・品不足・契約・条約・銀行）に出す数
TENDER_GOODS = 3  # 札を入れられる入札の行に名前を出す品目の数（残りは「など」）
UNEMPLOYMENT_RISE = 0.01  # 前のターンから完全失業率がこれだけ上がったら出す（主な変化の目安と同じ）

# 急ぐ順（上ほど急ぐ）
ORDER = [
    "first_update",
    "hunger",
    "food",
    "food_signal",
    "war",
    "regime",
    "bank",
    "treaty",
    "contract",
    "contract_change",
    "tender_claim",
    "power",
    "power_bill",
    "stopped",
    "shortage",
    "no_bloc_import",
    "unmet",
    "unmet_good",
    "unemployment",
    "politics",
    "transition",
    "fuel",
    "farm_fuel",
    "on_sale",
    "losing",
    "subsidy_budget",
    "merchant",
    "merchant_bloc",
    "yield_capped",
    "caretaker",
    "caretaker_contracts",
    "bloc_applicants",
    "tender_open",
    "industrial_zone",
    "private_entry",
    "orders",
    "bloc",
    "letters",
    "board",
]
RANK = {kind: i for i, kind in enumerate(ORDER)}
# 「注意」にはあるが今月すべきことには出さない種類（打つ手がない知らせ）
NOT_TODO = {"bonds_due"}

# 「注意」の行の行き先: 種類 → (URL の名前, ページの中の位置, リンクの文)。島の番号を付ける画面だけ
LINKS: dict[str, tuple[str, str, str]] = {
    "hunger": ("island_market", "", gettext_lazy("市場を見る")),
    "food": ("island_market", "", gettext_lazy("市場を見る")),
    "food_signal": ("island_trade", "", gettext_lazy("貿易の画面へ")),
    "war": ("island_military", "", gettext_lazy("軍の画面へ")),
    "treaty": ("island_diplomacy", "#proposals", gettext_lazy("外交の画面へ")),
    "power": ("island_facilities", "", gettext_lazy("施設の状態を見る")),
    "power_bill": ("island_orders", "", gettext_lazy("命令のページへ")),
    "stopped": ("island_facilities", "", gettext_lazy("施設の状態を見る")),
    "unmet": ("island_market", "", gettext_lazy("市場を見る")),
    "politics": ("island_politics", "", gettext_lazy("政治の画面へ")),
    "transition": ("island_politics", "", gettext_lazy("政治の画面へ")),
    "fuel": ("island_facilities", "", gettext_lazy("施設の状態を見る")),
    "on_sale": ("island_facilities", "", gettext_lazy("施設の状態を見る")),
    "losing": ("island_facilities", "", gettext_lazy("施設の状態を見る")),
    "merchant": ("trade_merchant", "#merchant", gettext_lazy("海外の商人のタブへ")),
    "merchant_bloc": ("trade_blocs", "#other-blocs", gettext_lazy("貿易圏のタブへ")),
    "yield_capped": ("island_fiscal", "", gettext_lazy("財政の画面へ")),
    "subsidy_budget": ("island_fiscal", "", gettext_lazy("財政の画面へ")),
    "caretaker": ("island_diplomacy", "", gettext_lazy("外交の画面へ")),
    "caretaker_contracts": ("trade_contracts", "#contracts", gettext_lazy("契約のタブへ")),
}
# 島の番号を付けない行き先
PLAIN_LINKS = {
    "letters": ("letters", gettext_lazy("公電を読む")),
    "board": ("board_notices", gettext_lazy("掲示板の知らせへ")),
}
# 1 件ずつの行が、同じ種類の「注意」と「次にすること」に代わる種類
ITEMIZED = {"stopped", "treaty"}


UNMET_ROWS = 4  # 品不足の財を 1 件ずつ出す件数


class Alert(NamedTuple):
    """「注意」の 1 行（kind は ORDER の種類。画面と国の要約には text だけを出す）。url と link は、
    種類ごとの決まった行き先（LINKS）でない所へつなぐときの、行き先とリンクの文。"""

    kind: str
    text: str
    url: str = ""
    link: str = ""


def with_hint(text: str, hint: str) -> str:
    """行の文に打てる手を添える（「。」でつなぐ。手がなければ文だけ）。"""
    hint = hint.strip()
    if not hint:
        return text
    return gettext("{text}。{hint}。").format(text=text, hint=hint.rstrip("。."))


def _row(kind: str, text: str, url: str, link_text: str) -> dict[str, Any]:
    return {"kind": kind, "text": text, "url": url, "link_text": link_text}


def _alert_row(island: m.Island, alert: Alert) -> dict[str, Any]:
    if alert.url:
        return _row(alert.kind, alert.text, alert.url, alert.link)
    if alert.kind in PLAIN_LINKS:
        name, link = PLAIN_LINKS[alert.kind]
        return _row(alert.kind, alert.text, reverse(name), link)
    name, anchor, link = LINKS[alert.kind]
    return _row(alert.kind, alert.text, reverse(name, args=[island.id]) + anchor, str(link))


def _capped(
    rows: list[dict[str, Any]], total: int, kind: str, more: str, url: str, link: str
) -> list[dict[str, Any]]:
    """CAP 件までと、残りがあれば「ほか N 件」の 1 行。"""
    out = rows[:CAP]
    if total > len(out):
        out.append(_row(kind, more.format(n=total - len(out)), url, link))
    return out


def _pending(island: m.Island) -> dict[str, set]:
    """命令の列に入っている返事・処理の命令（契約・条約・条件の変更・入札の番号、銀行と国庫直轄に
    変える施設のマス）。"""
    out: dict[str, set] = {
        "contract": set(),
        "treaty": set(),
        "bank": set(),
        "tender": set(),
        "change": set(),
        "bid": set(),
        "treasury": set(),
    }
    for kind, payload in island.orders.filter(status="pending").values_list("kind", "payload"):
        payload = payload or {}
        if kind in ("accept_contract", "cancel_contract"):
            out["contract"].add(payload.get("contract"))
        elif kind == "settle_tender_default":
            out["tender"].add(payload.get("contract"))
        elif kind in ("sign_treaty", "refuse_treaty"):
            out["treaty"].add(payload.get("treaty"))
        elif kind == "resolve_bank":
            out["bank"].add((payload.get("x"), payload.get("y")))
        elif kind in ("accept_contract_change", "refuse_contract_change"):
            out["change"].add(payload.get("change"))
        elif kind == "bid_tender" and payload.get("price") is not None:
            out["bid"].add(payload.get("tender"))  # 値段のない札は取り下げ
        elif kind == "set_accounting" and payload.get("accounting") == ACCOUNTING_TREASURY:
            out["treasury"].add((payload.get("x"), payload.get("y")))
    return out


def _stopped(island: m.Island, facilities: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [
        _row(
            "stopped",
            with_hint(
                gettext("{name}が止まっています（{status}）").format(
                    name=f["name"], status=f["status_text"]
                ),
                f.get("hint", ""),
            ),
            reverse("facility_page", args=[island.id, f["number"]]),
            gettext("施設のページへ"),
        )
        for f in facilities["stopped"]
    ]
    url = reverse("island_facilities", args=[island.id])
    more = gettext("ほかに止まっている施設が {n} か所あります")
    return _capped(rows, facilities["stopped_count"], "stopped", more, url, gettext("施設の一覧へ"))


def _continued_shortages(island: m.Island) -> list[tuple[int, str]]:
    """品不足がターンログで知らせるターン数（records.shortage.turns）以上続いている財。"""
    game = get_game()
    least = game.config.get("records.shortage")["turns"]
    streaks = ((island.economy or {}).get("ext") or {}).get("shortage") or {}
    return sorted(
        (-turns, good)
        for good, turns in streaks.items()
        if turns >= least and good in game.defs.goods
    )


def _shortages(
    island: m.Island, goods: list[tuple[int, str]], outside: bool
) -> tuple[list[dict[str, Any]], set[str]]:
    """続く品不足（_continued_shortages）の行と、行にした財。outside は貿易圏への案内が要る国か。"""
    game = get_game()
    state = display.island_for_naming(island) if goods else None
    settling = shortage_advice.settling(island)
    rows = [
        _row(
            "shortage",
            with_hint(
                gettext("{good}の品不足が {turns} ターン続いています").format(
                    good=game.defs.name("goods", good, display.defs_lang(game.defs)), turns=-turns
                ),
                shortage_advice.advice(state, good, settling, outside=outside)["text"]
                if i < CAP
                else "",
            ),
            reverse("market_good", args=[island.id, good]),
            gettext("品目のページへ"),
        )
        for i, (turns, good) in enumerate(goods)
    ]
    url = reverse("island_chain", args=[island.id])
    more = gettext("ほかに品不足の続いている品目が {n} あります")
    return _capped(rows, len(rows), "shortage", more, url, gettext("産業の鎖を見る")), {
        g for _, g in goods
    }


def _makers(good: str) -> tuple[list[str], list[str]]:
    """財 good を作る、建てられる施設の名前（地図の空いたマスに建てる物と、町のマスに建てる物）。"""
    defs = get_game().defs
    lang = display.defs_lang(defs)
    free: list[str] = []
    town: list[str] = []
    for kind, fdef in defs.facilities.items():
        if fdef.get("buildable", True) is False:
            continue
        if not any(good in (r.get("outputs") or {}) for r in (fdef.get("recipes") or {}).values()):
            continue
        (town if fdef.get("site") is not None else free).append(defs.name("facilities", kind, lang))
    return free, town


def short_goods(goods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """市場の一覧の行 goods のうち、品不足と知らせる財（UI-133）。足りない分が見せる量（0.1 単位）に
    届かない財は入れない（何十分の 1 台だけ欲しい機械など。割合も出せない）。"""
    return [g for g in goods if g.get("short") and g.get("lacking")]


def _unmet_goods(
    island: m.Island, goods: list[dict[str, Any]], blocs: trade.BlocAdvice | None = None
) -> list[dict[str, Any]]:
    """品不足の財を、買いたかった量に売りが足りなかった割合の大きい順に 1 件ずつ、作る施設の名前と
    一緒に。売りが残っていて、指値が届かずに買えなかっただけの財は出さない（UI-133）。"""
    picked = [(g["lacking"] / g["demand"], g) for g in short_goods(goods)]
    picked.sort(key=lambda p: -p[0])
    out = []
    state = display.island_for_naming(island) if picked else None
    settling = shortage_advice.settling(island)
    outside = (blocs or trade.bloc_advice(island)).outside
    for share, g in picked[:UNMET_ROWS]:
        free, town = _makers(g["good"])
        parts = [
            gettext(
                "{good}が足りません（売りに出た量は、買いたかった量の {pct}% でした）。"
            ).format(good=g["name"], pct=round((1 - share) * 100))
        ]
        # 何でも「建てる」と言わない（島で作れない物は輸入、作り方の替え、店の物は商業地。
        # NEC の 3 年の試し、2026-12-06。shortage_advice）
        advice = shortage_advice.advice(state, g["good"], settling, outside=outside)
        if advice["kind"] == "import":
            free, town = [], []
            url, link = reverse("island_trade", args=[island.id]), gettext("貿易の画面へ")
        elif advice["kind"] == "switch":
            url, link = reverse("island_facilities", args=[island.id]), gettext("施設の状態を見る")
        elif advice["kind"] == "commerce":
            url = reverse("island", args=[island.id]) + "#island-map"
            link = gettext("地図へ")
        else:
            if free:
                names = gettext("・").join(free)
                parts.append(gettext("作るのは {names} です。").format(names=names))
            if town:
                names = gettext("・").join(town)
                parts.append(gettext("{names}は町のマスを押して建てます。").format(names=names))
            if free or town:
                url = reverse("island", args=[island.id]) + "#island-map"
                link = gettext("地図で建てる")
            else:
                url, link = reverse("island_trade", args=[island.id]), gettext("貿易の画面へ")
        parts.append(advice["text"] + gettext("。"))
        row = _row("unmet_good", display.run_on(parts), url, link)
        row.update(good=g["good"], makers=free, town=town)
        out.append(row)
    return out


def _unemployment(
    island: m.Island, now: dict[str, float], before: dict[str, float]
) -> list[dict[str, Any]]:
    if "unemployment" not in now or "unemployment" not in before:
        return []
    if now["unemployment"] - before["unemployment"] < UNEMPLOYMENT_RISE - 1e-12:
        return []
    was = display.stat_text("unemployment", before["unemployment"], "%", "")
    is_ = display.stat_text("unemployment", now["unemployment"], "%", "")
    text = gettext(
        "完全失業率が {was} から {is_} に上がりました。止まった施設と、公共事業・失業手当を"
        "確かめます"
    ).format(was=was, is_=is_)
    # 村が町に育つと、自給の農家が職を探しに出る（建国から数年の失業の主な元。NEC の 3 年の
    # 試し、2026-12-06）
    left = int(before.get("subsistence", 0) - now.get("subsistence", 0))
    if left > 0:
        text = with_hint(
            text,
            gettext(
                "村が町に育ち、自給の農家だった {count} 人が職を探しています。工業団地を広げると、"
                "民間の会社が採算を見て工場を建て、人を雇います"
            ).format(count=f"{left:,}"),
        )
    return [
        _row(
            "unemployment",
            text,
            reverse("island_fiscal", args=[island.id]),
            gettext("財政の画面へ"),
        )
    ]


def _banks(island: m.Island, pending: set) -> list[dict[str, Any]]:
    """破綻して処理（命令 resolve_bank）を待っている銀行。"""
    game = get_game()
    failed = [
        row
        for row in island.facilities.filter(kind=game.config.get("banking.facility")).order_by(
            "number"
        )
        if row.built
        and (row.economy or {}).get("failed") is not None
        and (row.x, row.y) not in pending
    ]
    if not failed:
        return []
    state = display.island_for_naming(island)
    rows = []
    for row in failed:
        f = facility_from_row(row)
        name = facility_name(game.defs, game.config, state, f)
        rows.append(
            _row(
                "bank",
                gettext(
                    "{name}が破綻し、処理を待っています。救済・引き継ぎ・清算から選びます"
                    "（選ばなければ次のターンに引き継ぎ）"
                ).format(name=name),
                reverse("facility_page", args=[island.id, row.number]),
                gettext("施設のページへ"),
            )
        )
    url = reverse("island_finance", args=[island.id]) + "#banks"
    more = gettext("ほかに処理を待っている銀行が {n} あります")
    return _capped(rows, len(rows), "bank", more, url, gettext("金融の画面へ"))


def _treaties(island: m.Island, dip: dict[str, Any], pending: set) -> list[dict[str, Any]]:
    url = reverse("island_diplomacy", args=[island.id]) + "#proposals"
    rows = [
        _row(
            "treaty",
            gettext(
                "{from_name}から条約「{title}」の提案が届いています。署名か断りを選びます"
            ).format(from_name=t["from"]["name"], title=t["title"]),
            url,
            gettext("外交の画面へ"),
        )
        for t in dip.get("to_answer", [])
        if t["id"] not in pending
    ]
    more = gettext("ほかに返事をしていない条約の提案が {n} 件あります")
    return _capped(rows, len(rows), "treaty", more, url, gettext("外交の画面へ"))


def _contract_list(island: m.Island, state: dict[str, list], names: dict) -> list[dict[str, Any]]:
    """島が当事者の契約の行（契約のタブと同じ。申し込み中の条件の変更 changes も付ける）。"""
    return trade.contract_rows(
        state["contracts"], island.id, island.world.turn, names, None, state["contract_changes"]
    )


def _contracts(
    island: m.Island, contracts: list[dict[str, Any]], pending: set
) -> list[dict[str, Any]]:
    url = reverse("trade_contracts", args=[island.id]) + "#contracts"
    offered = [c for c in contracts if c["can_accept"] and c["id"] not in pending]
    rows = [
        _row(
            "contract",
            gettext(
                "{partner}から二国間契約の申し込みが来ています（こちらが{side}: "
                "{good} 1ターン {quantity} {unit}・1単位 {price}・{period}）。"
                "受けるか断るかを選びます"
            ).format(
                partner=c["partner_name"],
                side=c["side_name"],
                good=c["good_name"],
                quantity=display.exact_number_text(c["quantity"]),
                unit=c["unit"],
                price=display.with_carriage(
                    display.currency_prefix(c["currency_symbol"])
                    + display.exact_number_text(c["price"]),
                    c,
                ),
                period=_period(c),
            ),
            url,
            gettext("契約のタブへ"),
        )
        for c in offered
    ]
    more = gettext("ほかに申し込まれた契約が {n} 件あります")
    return _capped(rows, len(rows), "contract", more, url, gettext("契約のタブへ"))


def _change_terms(c: dict[str, Any], ch: dict[str, Any]) -> str:
    """条件の変更の申し込みで変える項目だけを、契約の申し込みの行と同じ書き方で並べる。"""
    parts = []
    if ch["quantity"] is not None:
        parts.append(
            gettext("1ターン {quantity} {unit}").format(
                quantity=f"{ch['quantity']:,g}", unit=c["unit"]
            )
        )
    if ch["price"] is not None:
        price = f"{display.currency_prefix(c['currency_symbol'])}{ch['price']:,g}"
        parts.append(gettext("1単位 {price}").format(price=price))
    if ch["indefinite"] or ch["turns"] is not None:
        parts.append(_period(ch))
    if ch.get("carriage_name"):
        parts.append(ch["carriage_name"])
    return gettext("・").join(parts)


def _period(row: dict[str, Any]) -> str:
    """契約の申し込み（か、条件の変更の申し込み）の期間の書き方。"""
    if row["indefinite"]:
        return gettext("無期限")
    return gettext("期間 {turns} ターン").format(turns=row["turns"])


def _contract_changes(
    island: m.Island, contracts: list[dict[str, Any]], pending: set, answered: set
) -> list[dict[str, Any]]:
    """相手から届いた、二国間契約の条件の変更の申し込み（FX-70）。受けるか断る命令を列に入れた物と、
    契約をやめる命令を列に入れた契約の物（やめると変更の申し込みも消える。answered は契約の返事と
    やめる命令の契約の番号。ネオンの見直し #9502）は出さない。返事をしなければ申し込みから
    KEEP_ENDED ターンで消える（契約のタブで受けるか断る。FX-119。掲示板 t/25 #133・#200）。"""
    url = reverse("trade_contracts", args=[island.id]) + "#contracts"
    link = gettext("契約のタブへ")
    rows = [
        _row(
            "contract_change",
            gettext(
                "{partner}から契約 {contract}番（こちらが{side}: {good}）の条件の変更の申し込みが"
                "来ています（変えた後: {terms}）。受けるか断るかを選べます。返事をしなければ、"
                "申し込みから {turns} ターンで消えます"
            ).format(
                partner=ch["proposer_name"],
                contract=c["id"],
                side=c["side_name"],
                good=c["good_name"],
                terms=_change_terms(c, ch),
                turns=KEEP_ENDED,
            ),
            url,
            link,
        )
        for c in contracts
        if c["id"] not in answered
        for ch in c["changes"]
        if not ch["mine"] and ch["id"] not in pending
    ]
    more = gettext("ほかに条件の変更の申し込みが {n} 件あります")
    return _capped(rows, len(rows), "contract_change", more, url, link)


def _open_tenders(
    island: m.Island, state: dict[str, list], names: dict, pending: set
) -> list[dict[str, Any]]:
    """受付中で、まだ札を入れていない札を入れられる入札（W-268。契約のタブの can_bid と同じ）を
    1 行にまとめる。札を入れる命令を列に入れた入札は数えない（掲示板 t/25 #133）。"""
    if not any(t["state"] == TENDER_OPEN and t["buyer"] != island.id for t in state["tenders"]):
        return []
    here = display.island_for_naming(island)
    port = port_of(here, get_game().config) is not None
    tenders = trade.tender_rows(state, island.id, island.world.turn, names, started(here), port)
    can = [
        t
        for t in tenders["open"]
        if t["can_bid"] and t["my_bid"] is None and t["id"] not in pending
    ]
    if not can:
        return []
    goods = list(dict.fromkeys(t["good_name"] for t in can))
    shown = gettext("・").join(goods[:TENDER_GOODS])
    if len(goods) > TENDER_GOODS:
        shown = gettext("{goods}など").format(goods=shown)
    text = gettext(
        "札を入れられる入札が {count} 件あります（{goods}。締め切りの一番早い物は{deadline}）"
    ).format(
        count=len(can),
        goods=shown,
        deadline=display.turn_text(min(t["deadline"] for t in can)),
    )
    url = reverse("trade_contracts", args=[island.id]) + "#tenders"
    return [_row("tender_open", text, url, gettext("契約のタブへ"))]


def _fuel_farms(island: m.Island, facilities: dict[str, Any], pending: set) -> list[dict[str, Any]]:
    """燃料が足りず、機械の畑の一部を手作業で動かしている農場（FM-51。facility_state の
    fuel_short）。独立採算の国営の農場は燃料に払える値段までしか買わないので、国庫直轄に変える手を
    添えて施設のページへ（国庫直轄に変える命令を列に入れた農場は出さない）。ほかは石油燃料の品目の
    ページへ（掲示板 t/25 #133、倭国さん）。"""
    game = get_game()
    fuel = game.defs.name("goods", fac.FUEL, display.defs_lang(game.defs))
    listed = facilities.get("fuel_short", [])
    rows = []
    for f in listed:
        if (f["x"], f["y"]) in pending:
            continue
        text = gettext(
            "{name}は{fuel}が要る量の {percent}% しかなく、残りの機械の畑を手作業で動かしています"
        ).format(name=f["name"], fuel=fuel, percent=f["fuel_percent"])
        if f["owner"] == OWNER_STATE and f["accounting"] == ACCOUNTING_SELF:
            hint = gettext(
                "独立採算では燃料に払える値段までしか買いません。会計方式を国庫直轄に変えると、"
                "今の相場で注文します"
            )
            url = reverse("facility_page", args=[island.id, f["number"]])
            link = gettext("施設のページへ")
        else:
            hint = gettext("{fuel}の値段と買えなかった量を品目のページで確かめます").format(
                fuel=fuel
            )
            url = reverse("market_good", args=[island.id, fac.FUEL])
            link = gettext("品目のページへ")
        rows.append(_row("farm_fuel", with_hint(text, hint), url, link))
    total = len(rows) + max(0, facilities.get("fuel_short_count", 0) - len(listed))
    url = reverse("island_facilities", args=[island.id])
    more = gettext("ほかに燃料が足りず手作業で動いている農場が {n} か所あります")
    return _capped(rows, total, "farm_fuel", more, url, gettext("施設の一覧へ"))


def _regime(island: m.Island) -> list[dict[str, Any]]:
    """首都が落ちて体制が倒れ、選び直し（命令 choose_regime）を待っている（軍の画面と同じ値）。"""
    politics = (island.ext or {}).get("politics") or {}
    if politics.get("reselect") is None:
        return []
    until = (politics.get("transition") or {}).get("until")
    text = gettext("体制が倒れました。体制を選び直します")
    if until is not None:
        text += gettext("（{until}までに決めないと、今の体制のまま固まります）").format(
            until=display.turn_text(until)
        )
    return [
        _row("regime", text, reverse("island_military", args=[island.id]), gettext("軍の画面へ"))
    ]


def _tender_claims(island: m.Island, state: dict[str, list], pending: set) -> list[dict[str, Any]]:
    """入札の契約で届かなかった分の罰金を、取る・許す・やめるから選ぶ（W-268、FX-72）。"""
    url = reverse("trade_contracts", args=[island.id]) + "#tenders"
    contracts = sorted(
        {c["contract"] for c in state["tender_claims"] if c["payee"] == island.id} - pending
    )
    link = gettext("契約のタブへ")
    text = gettext(
        "入札の契約 {contract}番で届かなかった分の罰金を、取るか許すか契約をやめるかを選べます"
        "（決めないと発生から {turns} ターン後に取ります）"
    )
    rows = [
        _row("tender_claim", text.format(contract=n, turns=CLAIM_TURNS), url, link)
        for n in contracts
    ]
    more = gettext("ほかに罰金を決める入札の契約が {n} 件あります")
    return _capped(rows, len(rows), "tender_claim", more, url, link)


def _blocs(
    island: m.Island,
    state: dict[str, list],
    blocs: trade.BlocAdvice,
) -> list[dict[str, Any]]:
    """代表をしている圏への加盟の申し込みと、どの圏にも入っていないこと（入れる圏があるとき）。"""
    url = reverse("trade_blocs", args=[island.id])
    rows = []
    member = [b for b in state["blocs"] if island.id in b["members"]]
    for b in member:
        if b["rep"] == island.id and b.get("applicants"):
            rows.append(
                _row(
                    "bloc_applicants",
                    gettext(
                        "貿易圏「{name}」に加盟の申し込みが {count} 件あります"
                        "（代表の承認を待っています）"
                    ).format(name=b["name"], count=len(b["applicants"])),
                    url + "#blocs",
                    gettext("貿易圏のタブへ"),
                )
            )
    if blocs.outside and blocs.count:
        text = gettext("どの貿易圏にも入っていません。入れる貿易圏が {count} あります").format(
            count=blocs.count
        )
        rows.append(_row("bloc", text, url + "#other-blocs", gettext("貿易圏のタブへ")))
    return rows


def _no_bloc_import(
    island: m.Island, blocs: trade.BlocAdvice, shortages: list[tuple[int, str]]
) -> list[dict[str, Any]]:
    """圏の市場で扱う財の品不足が続くとき、加盟か二国間契約へ案内する（UI-135）。"""
    if not blocs.outside or not shortages or shortage_advice.settling(island):
        return []
    defs = get_game().defs
    market = set(tradable_goods(defs))
    goods = [g for _, g in shortages if g in market]
    if not goods:
        return []
    shown = gettext("・").join(defs.name("goods", g, display.defs_lang(defs)) for g in goods[:3])
    if len(goods) > 3:
        shown = gettext("{goods}など").format(goods=shown)
    if blocs.count:
        text = gettext(
            "どの貿易圏にも入っていないので、足りない{goods}を貿易圏の市場から買えません。"
            "入れる貿易圏が {count} あります"
        ).format(goods=shown, count=blocs.count)
        url = reverse("trade_blocs", args=[island.id]) + "#other-blocs"
        return [_row("no_bloc_import", text, url, gettext("貿易圏のタブへ"))]
    text = gettext(
        "どの貿易圏にも入っていないので、足りない{goods}の輸入は二国間の契約だけです"
    ).format(goods=shown)
    url = reverse("trade_contracts", args=[island.id]) + "#contracts"
    return [_row("no_bloc_import", text, url, gettext("契約のタブへ"))]


# 貿易の画面の「いますべきこと」に出す種類（W-247 (6)）
TRADE_KINDS = (
    "contract",
    "contract_change",
    "caretaker_contracts",
    "tender_claim",
    "tender_open",
    "merchant",
    "merchant_bloc",
    "no_bloc_import",
    "bloc_applicants",
    "bloc",
)


def _trade_itemized(
    island: m.Island,
    pending: dict[str, set],
    blocs: trade.BlocAdvice,
    shortages: list[tuple[int, str]],
) -> list[dict[str, Any]]:
    """今月すべきことの貿易の行のうち、世界の貿易の状態から作る物（申し込まれた契約・条件の変更の
    申し込み・罰金を決める入札の契約・札を入れられる入札・貿易圏）。"""
    state = trade.world_state(island.world)
    names = trade.directory(island.world) if state["contracts"] or state["tenders"] else {}
    contracts = _contract_list(island, state, names) if state["contracts"] else []
    return (
        _contracts(island, contracts, pending["contract"])
        + _contract_changes(island, contracts, pending["change"], pending["contract"])
        + _tender_claims(island, state, pending["tender"])
        + _open_tenders(island, state, names, pending["bid"])
        + _blocs(island, state, blocs)
        + _no_bloc_import(island, blocs, shortages)
    )


def _ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """圏の案内が具体的な行にあれば、末尾の案内は重ねない（ホーム・貿易共通）。"""
    if any(r["kind"] in ("merchant_bloc", "no_bloc_import") for r in rows):
        rows = [r for r in rows if r["kind"] != "bloc"]
    return sorted(rows, key=lambda r: RANK.get(r["kind"], len(ORDER)))


def trade_rows(
    island: m.Island, alerts: list[Alert], blocs: trade.BlocAdvice | None = None
) -> list[dict[str, Any]]:
    """今月すべきことのうち、貿易の種類（TRADE_KINDS）の行だけ（貿易の画面の「いますべきこと」）。
    rows と同じ作り方で、貿易の行だけを作る（次にすることに貿易の種類はなく、貿易の行が代わる
    「注意」もないので、rows の答えから TRADE_KINDS の行を抜いたものと同じになる）。alerts は
    持ち主の「注意」（海外の商人と、休止の間に留守の政府が受けた契約の行だけを使う）。"""
    blocs = blocs or trade.bloc_advice(island)
    shortages = _continued_shortages(island) if blocs.outside else []
    out = _trade_itemized(island, _pending(island), blocs, shortages)
    out += [_alert_row(island, a) for a in alerts if a.kind in TRADE_KINDS]
    return _ordered(out)


def rows(
    island: m.Island,
    alerts: list[Alert],
    steps: list[dict[str, Any]],
    facilities: dict[str, Any],
    goods: list[dict[str, Any]],
    dip: dict[str, Any],
    now: dict[str, float],
    before: dict[str, float],
    blocs: trade.BlocAdvice | None = None,
) -> list[dict[str, Any]]:
    """今月すべきこと（急ぐ順）。alerts は持ち主の「注意」、steps は「次にすること」、
    facilities は facility_state、goods は国の要約の財、dip は diplomacy.brief、now と before は
    今と前のターンの統計。"""
    pending = _pending(island)
    blocs = blocs or trade.bloc_advice(island)
    shortages = _continued_shortages(island)
    shortage_rows, short = _shortages(island, shortages, blocs.outside)
    itemized = (
        _stopped(island, facilities)
        + shortage_rows
        + _unmet_goods(island, goods, blocs)
        + _unemployment(island, now, before)
        + _banks(island, pending["bank"])
        + _treaties(island, dip, pending["treaty"])
        + _fuel_farms(island, facilities, pending["treasury"])
        + _regime(island)
        + _trade_itemized(island, pending, blocs, shortages)
    )
    covered = set(ITEMIZED)
    # 品不足の財が全部「品不足が続いています」の行にあれば、名前を並べるだけの行は要らない
    now_short = {g["good"] for g in short_goods(goods)}
    if now_short and now_short <= short:
        covered.add("unmet")
    out = list(itemized)
    step_rows = [
        _row(s["key"], s["text"], s["url"], s["link_text"])
        for s in steps
        if s["key"] not in covered
    ]
    out += step_rows
    covered |= {r["kind"] for r in step_rows}
    out += [_alert_row(island, a) for a in alerts if a.kind not in covered | NOT_TODO]
    return _ordered(out)
