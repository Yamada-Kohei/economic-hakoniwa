"""補助金の予算の注意（UI-115。W-342、公開世界の掲示板 t/24 #23〜#25・まとめ t/36 の Q.2050）。

補助金（生産補助・設備投資補助・救済補助と輸出補助）は、補助金の年の予算（fiscal.budget の
subsidies）の月割りから払い、足りなければ比例で減らす（FM-27・FS-20）。建国のときの予算は 0 なので、
予算を決めずに補助を出すと何も払われないのに、どこにも知らせが出なかった（公開世界の島 8 の
製油所は、補助を出しても予算が 0 で払われず、動かなかった）。持ち主に、ホームの「注意」と
「今月すべきこと」・財政の画面・補助を出す命令の注意で、同じことを知らせる。

輸出補助は、独立採算の商社に払うときだけ補助金の予算を使う。国庫直轄の商社（計画経済で命令から
建てた商社や、計画経済へ移るときに国有にした商社）の輸出補助は予算を使わず帳簿にだけ残るので、
予算の注意には数えない（exports_from_budget）。建国・移し替え・再開業で自動で開く商社は、どの
経済体制でも独立採算。

どの値も今の島の政策と施設と直近のターンの統計を読むだけで、ターンの計算は変えない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core import ledger
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import (
    SUBSIDIES,
    SUBSIDY_CAPPED,
    SUBSIDY_UNPAID,
    SUBSIDY_WANTED,
    default_accounting,
    entity_of,
    is_stopped,
)
from hakoniwa_core.state.model import ACCOUNTING_SELF, OWNER_STATE
from server.game import get_game
from server.web import display
from server.world import models as m
from server.world.repository import facility_from_row, island_from_row

KIND = "subsidy_budget"  # 「注意」と「今月すべきこと」の種類（todo.ORDER）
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


def exports_from_budget(island: m.Island) -> bool:
    """島の輸出補助を補助金の予算から払うか。動いている商社のどれかが独立採算なら払う（国庫直轄の
    商社の輸出補助は予算を使わない。貿易の段の _export_subsidy）。閉鎖の途中の商社と、差し押さえて
    管財人が動かしていない商社は輸出しないので見ない（貿易の段の traders_of と同じ。ネオンの見直し
    #9636）。建った商社がどれも止まっていれば、動き出したときに払う相手として建った商社で見る。
    商社がまだなければ、これから建てる国営の商社の会計の既定（経済体制の state_accounting）で見る
    （自動で開く商社はどの体制でも独立採算だが、開いた後は建った商社の会計で見るので、ずれは商社の
    無い間だけで、その間は輸出補助も払われない）。"""
    game = get_game()
    kind = game.config.get("trade.trader_facility")
    built = [facility_from_row(r) for r in island.facilities.filter(kind=kind, built=True)]
    running = [f for f in built if not is_stopped(f)] or built
    if running:
        return any(entity_of(game.config, f) != ledger.GOV for f in running)
    state = island_from_row(island)
    return default_accounting(game.defs, state, kind, OWNER_STATE) == ACCOUNTING_SELF


def live(policy: Mapping[str, Any], turn: int, exports: bool = True) -> dict[str, int]:
    """次のターンにも補助金の予算から払う補助の数（種類 → 件数。輸出補助は品目の数）。turn は
    済んだターン（補助金は期限のターン until まで払う）。exports が偽なら輸出補助を数えない
    （国庫直轄の商社しかない島。exports_from_budget）。"""
    out: dict[str, int] = {}
    for s in policy.get("subsidies") or []:
        if s.get("until", 0) > turn and s.get("rate", 0) > 0:
            out[s["kind"]] = out.get(s["kind"], 0) + 1
    if exports:
        n = sum(1 for amount in (policy.get("export_subsidies") or {}).values() if amount > 0)
        if n:
            out[EXPORT] = n
    return out


def _live(island: m.Island) -> dict[str, int]:
    """島がいま補助金の予算から払う補助の数（live）。"""
    policy = island.policy or {}
    exports = any(amount > 0 for amount in (policy.get("export_subsidies") or {}).values())
    return live(policy, island.world.turn, exports and exports_from_budget(island))


def what(counts: Mapping[str, int]) -> str:
    """出している補助の数の文（例: 生産補助 2 件・輸出補助 1 品目）。"""
    return gettext("・").join(
        str(text).format(n=counts[kind]) for kind, text in PARTS.items() if counts.get(kind)
    )


def warning(island: m.Island, stats: Mapping[str, float]) -> str | None:
    """持ち主に出す補助金の予算の注意の文（なければ None）。stats は直近のターンの統計。

    出している補助があって年の予算が 0 なら、払われていないこと。予算があっても直近のターンに
    払えなかった補助があれば、その額と、1 ターンの上限を使い切ったのか（払うときに上限で止まった
    額 subsidy.capped がある）、国庫が足りなかったのか。額は補助金の予算から払う分だけ（独立採算の
    商社への輸出補助を含み、国庫直轄の商社の輸出補助は含まない。subsidy.wanted・subsidy.unpaid）。"""
    policy = island.policy or {}
    counts = _live(island)
    if not counts:
        return None
    year = _year(policy)
    if year <= 0:
        return gettext(
            "補助金の年の予算が 0 なので、出している補助（{what}）は払われていません。"
            "財政の画面で補助金の年の予算を決めてください"
        ).format(what=what(counts))
    unpaid = stats.get(SUBSIDY_UNPAID, 0)
    if unpaid <= 0:
        return None
    wanted = stats.get(SUBSIDY_WANTED, 0)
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
    return {"subsidy_warning": warning(island, stats) or "", "subsidies_live": what(_live(island))}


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
    （列を丸ごと置き換える送りは、送った列を渡す）。国庫直轄の商社しかない島の輸出補助は補助金の
    予算を使わないので、注意しない。"""
    policy = island.policy or {}
    if queued is None:
        queued = island.orders.filter(status="pending").values_list("kind", "payload")
    if kind == "set_budget":
        value = payload.get(SUBSIDIES)
        if not (isinstance(value, int | float) and value <= 0):
            return []
        counts = _live(island)
        if counts:
            return [
                gettext(
                    "補助金の年の予算を 0 にすると、出している補助（{what}）は払われなくなります。"
                ).format(what=what(counts))
            ]
        return []
    if kind not in ("set_subsidy", "set_export_subsidy") or not _giving(kind, payload):
        return []
    if kind == "set_export_subsidy" and not exports_from_budget(island):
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
    unpaid = stats.get(SUBSIDY_UNPAID, 0)
    if unpaid > 0:
        currency = (island.names or {}).get("currency_symbol", "")
        return [
            gettext(
                "直近のターンも補助金の予算か国庫が足りず、補助 {unpaid} が払われませんでした。"
                "補助を足すと、払われない分が増えます。"
            ).format(unpaid=display.money_text(round(unpaid), currency))
        ]
    return []
