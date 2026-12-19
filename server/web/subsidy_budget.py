"""補助金の予算の注意（UI-115。W-342、公開世界の掲示板 t/24 #23〜#25・まとめ t/36 の Q.2050）。

補助金（生産補助・設備投資補助・救済補助と輸出補助）は、補助金の年の予算（fiscal.budget の
subsidies）の月割りから払い、足りなければ比例で減らす（FM-27・FS-20）。建国のときの予算は 0 なので、
予算を決めずに補助を出すと何も払われないのに、どこにも知らせが出なかった（公開世界の島 8 の
製油所は、補助を出しても予算が 0 で払われず、動かなかった）。持ち主に、ホームの「注意」と
「今月すべきこと」・財政の画面・補助を出す命令の注意で、同じことを知らせる。

どの値も今の島の政策と直近のターンの統計を読むだけで、ターンの計算は変えない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import SUBSIDIES, SUBSIDY_CAPPED, SUBSIDY_UNPAID, SUBSIDY_WANTED
from server.web import display
from server.world import models as m

KIND = "subsidy_budget"  # 「注意」と「今月すべきこと」の種類（todo.ORDER）
EXPORT_PAID = "trade.export_subsidies"  # 輸出補助の払えた額（1ターン）
EXPORT_UNPAID = "trade.subsidy_unpaid"  # 輸出補助の払えなかった額（1ターン）
EXPORT = "export"  # 輸出補助の数え（品目の数）

# 出している補助の数の文（種類ごと。輸出補助は品目の数）
PARTS = {
    "production": gettext_lazy("生産補助 {n} 件"),
    "capital": gettext_lazy("設備投資補助 {n} 件"),
    "bailout": gettext_lazy("救済補助 {n} 件"),
    EXPORT: gettext_lazy("輸出補助 {n} 品目"),
}


def _year(policy: Mapping[str, Any]) -> int:
    """補助金の年の予算。"""
    return int((policy.get("budget") or {}).get(SUBSIDIES, 0) or 0)


def live(policy: Mapping[str, Any], turn: int) -> dict[str, int]:
    """次のターンにも払う補助の数（種類 → 件数。輸出補助は品目の数）。turn は済んだターン
    （補助金は期限のターン until まで払う）。"""
    out: dict[str, int] = {}
    for s in policy.get("subsidies") or []:
        if s.get("until", 0) > turn and s.get("rate", 0) > 0:
            out[s["kind"]] = out.get(s["kind"], 0) + 1
    exports = sum(1 for amount in (policy.get("export_subsidies") or {}).values() if amount > 0)
    if exports:
        out[EXPORT] = exports
    return out


def what(counts: Mapping[str, int]) -> str:
    """出している補助の数の文（例: 生産補助 2 件・輸出補助 1 品目）。"""
    return gettext("・").join(
        str(text).format(n=counts[kind]) for kind, text in PARTS.items() if counts.get(kind)
    )


def warning(island: m.Island, stats: Mapping[str, float]) -> str | None:
    """持ち主に出す補助金の予算の注意の文（なければ None）。stats は直近のターンの統計。

    出している補助があって年の予算が 0 なら、払われていないこと。予算があっても直近のターンに
    払えなかった補助があれば、その額と、1 ターンの上限を使い切ったのか（払うときに上限で止まった
    額 subsidy.capped がある）、国庫が足りなかったのか。"""
    policy = island.policy or {}
    counts = live(policy, island.world.turn)
    if not counts:
        return None
    year = _year(policy)
    if year <= 0:
        return gettext(
            "補助金の年の予算が 0 なので、出している補助（{what}）は払われていません。"
            "財政の画面で補助金の年の予算を決めてください"
        ).format(what=what(counts))
    unpaid = stats.get(SUBSIDY_UNPAID, 0) + stats.get(EXPORT_UNPAID, 0)
    if unpaid <= 0:
        return None
    wanted = stats.get(SUBSIDY_WANTED, 0) + stats.get(EXPORT_PAID, 0) + stats.get(EXPORT_UNPAID, 0)
    currency = (island.names or {}).get("currency_symbol", "")
    month = year // TURNS_PER_YEAR
    values = {
        "month": display.money_text(month, currency),
        "wanted": display.money_text(round(wanted), currency),
        "unpaid": display.money_text(round(unpaid), currency),
        "what": what(counts),
    }
    if stats.get(SUBSIDY_CAPPED, 0) > 0:
        return gettext(
            "補助金の予算の 1 ターンの上限 {month} を使い切り、直近のターンの補助 {wanted} のうち"
            " {unpaid} が払われませんでした（出している補助: {what}）。"
            "補助金の年の予算を増やすか、補助を減らしてください"
        ).format(**values)
    return gettext(
        "国庫が足りず、直近のターンの補助 {wanted} のうち {unpaid} が払われませんでした"
        "（出している補助: {what}）"
    ).format(**values)


def view(island: m.Island, stats: Mapping[str, float]) -> dict[str, Any]:
    """財政の画面に出す補助金の予算の注意と、出している補助の数の文（持ち主だけ）。"""
    counts = live(island.policy or {}, island.world.turn)
    return {"subsidy_warning": warning(island, stats) or "", "subsidies_live": what(counts)}


def _giving(kind: str, payload: Mapping[str, Any]) -> bool:
    """補助を出す（やめるのでない）命令か。"""
    value = payload.get("rate") if kind == "set_subsidy" else payload.get("amount")
    return isinstance(value, int | float) and value > 0


def _queued_year(year: int, queued: Iterable[tuple[Any, Any]]) -> int:
    """列の予算の命令のうち、最後に補助金の年の予算を決めるものの額（なければ今の予算）。"""
    for kind, payload in queued:
        if kind == "set_budget" and isinstance(payload, Mapping) and SUBSIDIES in payload:
            value = payload[SUBSIDIES]
            year = int(value) if isinstance(value, int | float) else year
    return year


def order_notes(
    island: m.Island,
    kind: str,
    payload: Mapping[str, Any],
    queued: Iterable[tuple[Any, Any]] | None = None,
) -> list[str]:
    """補助を出す命令（set_subsidy・set_export_subsidy）と、補助金の予算を 0 にする予算の命令
    （set_budget）への注意。queued は命令の列の（種類, 中身）。None なら待っている命令の列を読む
    （列を丸ごと置き換える送りは、送った列を渡す）。"""
    policy = island.policy or {}
    if queued is None:
        queued = island.orders.filter(status="pending").values_list("kind", "payload")
    if kind == "set_budget":
        value = payload.get(SUBSIDIES)
        counts = live(policy, island.world.turn)
        if isinstance(value, int | float) and value <= 0 and counts:
            return [
                gettext(
                    "補助金の年の予算を 0 にすると、出している補助（{what}）は払われなくなります。"
                ).format(what=what(counts))
            ]
        return []
    if kind not in ("set_subsidy", "set_export_subsidy") or not _giving(kind, payload):
        return []
    if _queued_year(_year(policy), queued) <= 0:
        return [
            gettext(
                "補助金の年の予算が 0 なので、このままでは補助は払われません（建国のときの予算は"
                " 0 です）。財政の命令で補助金の年の予算を決めてください（同じ列で決めれば、"
                "その予算から払います）。"
            )
        ]
    _, stats = display.latest_stats(island)
    unpaid = stats.get(SUBSIDY_UNPAID, 0) + stats.get(EXPORT_UNPAID, 0)
    if unpaid > 0:
        currency = (island.names or {}).get("currency_symbol", "")
        return [
            gettext(
                "直近のターンも補助金の予算か国庫が足りず、補助 {unpaid} が払われませんでした。"
                "補助を足すと、払われない分が増えます。"
            ).format(unpaid=display.money_text(round(unpaid), currency))
        ]
    return []
