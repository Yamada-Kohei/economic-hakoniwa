"""二国間契約（フェーズ3-1）。

一方の政府が命令で「相手・財・1ターンの量・値段・通貨・期間」を示し、相手が命令で受けると、次の
ターンから効きます。売り手の国は国の倉庫から出し（足りなければ、ほかの注文の後に
島の市場で買う）、買い手の国は国庫から契約の通貨で払い、届いた物は国の倉庫に入ります。届いた物の行き先は買い手
が契約ごとに決めます（delivery。2026-10-15 セビーリャさんの決定「契約で選ぶ」）: market（既定）は
売り切れるまで毎ターン島の市場の値段で売りに出し、warehouse は国の倉庫に置いたまま（命令
warehouse_trade で売るか使う）にします。傷みやすい物はどちらでもすぐ市場に出します。買い手が申し込む
ときは申し込みの命令で、売り手が申し込んだ契約は受ける命令で決めます。外貨が要るときは、政府
が中央銀行の持っている外貨から先に受け取り、足りない分を為替の市場で買います（2026-10-20
セビーリャさんの決定「国の契約だけ」。modules/trade の _from_reserve）。物かお金が足りないターンは
払える分だけ履行し、不足を両方のログと契約の記録に残します。入札の契約には罰金がかかります。
外貨が足りなかったときは、どこからいくら用意できたかを fx に残します。どちらからでも命令でやめられ、
やめるのは trade.contract_cancel_turns ターン後です。無期限の契約（indefinite。FX-68、W-266）は
満期がなく、やめる命令から同じターン数の後か、当事者の島が世界から消えたら終わります。

通貨は、どちらかの国の通貨です。切り替え trade.contract_bloc_currency（FX-112。公開世界の掲示板
t/25 #176）が入なら、両方の国が入っている貿易圏の決済通貨も選べます。見るのは申し込むときと受ける
とき（条約の契約の条項は提案と署名のとき）で、島の順番によらないよう、どちらもその段の初めに取った
圏の写し（settled_blocs）で見ます。結んだ後は、圏を抜けても決済通貨が替わっても、契約の通貨は変わり
ません。通貨を発行した国の島が世界から消えた契約は、当事者の島が消えたときと同じに終わります。

契約は ``world.ext["trade"]["contracts"]`` に辞書で持ちます: id・seller・buyer（島）・proposer・
good・qty（1ターンの量。1000 分の 1 単位）・price（1 単位の値段。契約の通貨）・currency・
turns（期間。無期限なら None）・indefinite（無期限の契約は True）・
state（proposed・active・ended）・start・end（このターンの前まで効く。無期限で有効な間は None、
終わると決まったらそのターン）・
delivered・paid・short（直近の不足の量）・delivery（届いた物の行き先。ない契約は market）・
aid（物の援助。フェーズ3-3。値段 0 で、相手の承諾なしに次のターンから効く）・
treaty（条約の契約の条項から始まった契約の、条約の番号。フェーズ4-1 の②。条約が効いたターンの次の
ターンから効く）・tender（入札で結んだ契約の、入札の番号。W-268。届かない分に罰金がかかる。tenders.py）・
terminated_by（入札の契約を、損をした国が罰金を取ったうえで終えたとき、その国）・
cancelled_by（解約を申し入れた島）・notes（命令に添えた短い文 [{by, turn, text}]。新しい 4 件。
2026-12-05）・short_why・short_turn（直近の不足のわけと、不足したターン。
条約の見張りが読む）・fx（直近のターンに
外貨が足りず届かなかったとき、買い手の政府がその通貨をどこからいくら用意できたか。turn・need・
had・reserve・market・short。どれも買い手の島で、このターンにその通貨で払う契約の分の合計）。

届いた物の行き先は、買い手が命令 set_contract_delivery で結んだまま替えられます（FX-69。相手の
承諾は要らず、命令を処理したときに海の上の荷の行き先も書き換えます。条約の契約は替えられません）。
量・値段・期間の変更は、申し込みを相手が受けて初めて効きます（FX-70）。申し込みは
``world.ext["trade"]["contract_changes"]`` に辞書で持ちます:
id・contract・proposer（申し込んだ島）・
qty・price・turns・indefinite（変えない項目は None）・created（申し込んだターン）・accepted
（受けたターンの番号。受けていなければ None）。契約ごとに国ごとに 1 つで、出し直すと置き換わり、
何も書かずに出すと取り下げます。受けた変更は、受けたターンの履行が前の条件で済んだ後、
contracts.close の満期を見る前に効かせます。断れば（FX-119）すぐ消え、返事をしなければ 12 ターンで
消えます。どちらも前の条件のまま続きます。物の援助・条約・入札の
契約は条件を変えられません。やめる命令を出した契約（cancelled_by がある契約）は変更を申し込めず
受けられず、申し込み中の変更も消えます。

荷を運ぶ船（SH-01〜SH-07。trade.contract_carriage が入の時だけ。modules/trade/carriage.py）: 船を
手配して運賃を払う側を、契約の申し込み・変更・入札・条約の条項で選びます。契約の carriage に残すのは
seller（売り手が運ぶ。値段は運賃込み）の時だけで、ない契約は買い手が運びます。物の援助は、いつも送る国
が運びます。ほかに freight_log（直近のターンの運賃）・carried（直近のターンに荷を運んだ船の内訳）・
short_by（直近の不足が、ふつうと違う側のわけだった時の、その国。fault_of）・ship_call（手配する国が
船を頼めない間、代わりに船を足す国。SH-24）を残します。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.state import IslandState, LogEntry, WorldState
from hakoniwa_core.trade import KEY, currency_label, next_id, ships, world_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import QUANTITY_SCALE, from_milli

PROPOSED = "proposed"
ACTIVE = "active"
ENDED = "ended"
KEEP_ENDED = 12  # 終わった契約を記録に残すターン数
MARKET = "market"  # 届いた物を島の市場に売りに出す（既定）
WAREHOUSE = "warehouse"  # 届いた物を国の倉庫に置いておく
DELIVERIES = (MARKET, WAREHOUSE)
BY_BUYER = "buyer"  # 買い手の国が船を手配し、運賃を払う（既定）
BY_SELLER = "seller"  # 売り手の国が船を手配し、運賃を払う（値段は運賃込み。SH-02）
CARRIAGES = (BY_BUYER, BY_SELLER)
FREIGHT_LOG = "freight_log"  # 契約: 直近のターンの [運賃（契約の通貨）, 量]。運賃の見込みの元
# 契約: 直近のターンに荷を運んだ船。{"turn": ターン, "loads": [[船の国（外国の船は −1）, 量, 運賃],
# …]}
CARRIED = "carried"
# 契約: 手配する国が船を頼めない間、足りない船を数えた国（SH-24）。{"by": 島, "turn": 最後に数えた
# ターン, "load": 要る船の重さ}
SHIP_CALL = "ship_call"
NOTE_MAX = 120  # 命令に添える短い文（note）の字数の上限（orders.yaml の maxLength と同じ）
KEEP_NOTES = 4  # 契約に残す添え書きの数（新しい物から）

# 貿易圏ごとの（決済通貨, 加盟国）。段の初めに 1 度だけ取る写し（FX-112）
Settled = list[tuple[int, frozenset[int]]]


def delivery_of(c: dict[str, Any]) -> str:
    """契約で届いた物の行き先（決める前の契約は市場）。"""
    return c.get("delivery") or MARKET


def carriage_of(c: dict[str, Any], config: GameConfig) -> str:
    """契約 c（申し込み・入札・条約の条項も）の荷を運ぶ船を手配し、運賃を払う側（SH-02）。物の援助
    はいつも送る国（もらう国が払う形では、もらう国が送る国の通貨を買わないと運べない）。
    trade.contract_carriage が切なら、入の間に結んだ契約と援助も、今までどおり買い手。"""
    if not ships.contract_carriage_on(config):
        return BY_BUYER
    return BY_SELLER if c.get("aid") else c.get("carriage") or BY_BUYER


def fault_of(c: dict[str, Any]) -> int | None:
    """契約の直近の不足が、どちらの国のわけか: 物と港は売り手、お金と外貨と船は、足りなかった側
    （ふつうは買い手。売り手が運ぶ契約の運賃と船は売り手で、short_by に残る）、荷を下ろす港がない
    （dock）のは買い手。封鎖・禁輸はどちらのわけでもなく None。"""
    if c.get("short_by") is not None:
        return c["short_by"]
    return _usual_fault(c, c.get("short_why"))


def _usual_fault(c: dict[str, Any], why: str | None) -> int | None:
    if why in ("goods", "port"):
        return c["seller"]
    if why in ("money", "fx", "freight", "ships", "dock"):
        return c["buyer"]
    return None


def note_short(c: dict[str, Any], why: str, turn: int, by: int | None = None) -> None:
    """直近の不足のわけとターンを契約に残す（条約の見張り・NPC ユーザーの覚え・画面が読む）。by は、
    わけのある国。"""
    c["short_why"], c["short_turn"] = why, turn
    if by is not None and by != _usual_fault(c, why):
        c["short_by"] = by
    else:
        c.pop("short_by", None)


def _keep_carriage(record: dict[str, Any], carriage: str | None) -> None:
    """運ぶ側を記録に残す。残すのは売り手が運ぶ時だけ（SH-10。切の世界の記録を変えない）。"""
    if carriage == BY_SELLER:
        record["carriage"] = BY_SELLER
    else:
        record.pop("carriage", None)


def running(c: dict[str, Any], turn: int) -> bool:
    """turn に効いている契約か（無期限で終わりの決まっていない契約は、始まった後ずっと）。"""
    return c["state"] == ACTIVE and c["start"] <= turn and (c["end"] is None or turn < c["end"])


def in_term(c: dict[str, Any], turn: int) -> bool:
    """turn に履行する月だった契約か。貿易の段の後で見るときに使う（最後の月の契約は、その段で
    終わりにしてある）。申し込み中の契約は start が 0、この月に受けた契約は次のターンから。"""
    return 0 < c["start"] <= turn and (c["end"] is None or turn < c["end"])


def _end_after(turn: int, c: dict[str, Any]) -> int | None:
    """受けたターン turn の契約の終わり（無期限なら None）。"""
    return None if c.get("indefinite") else turn + 1 + c["turns"]


def contracts(world: WorldState) -> list[dict[str, Any]]:
    return world_state(world)["contracts"]


def find(world: WorldState, contract_id: int) -> dict[str, Any] | None:
    for c in contracts(world):
        if c["id"] == contract_id:
            return c
    return None


def _missing(world: WorldState, c: dict[str, Any]) -> bool:
    """売る国・買う国・通貨を発行した国のどれかの島が、世界から消えたか（管理画面で島を消した。
    PL-58）。"""
    return any(c[key] not in world.islands for key in ("seller", "buyer", "currency"))


def _effective(world: WorldState, c: dict[str, Any], turn: int) -> bool:
    """turn に履行する契約か。当事者か通貨を発行した国の島が消えた契約は履行せず、ターンの終わりに
    終える（close）。"""
    return running(c, turn) and not _missing(world, c)


def active(world: WorldState, turn: int) -> list[dict[str, Any]]:
    """このターンに履行する契約（番号の順）。"""
    return [c for c in contracts(world) if _effective(world, c, turn)]


def of_island(world: WorldState, island_id: int) -> list[dict[str, Any]]:
    return [c for c in contracts(world) if island_id in (c["seller"], c["buyer"])]


# --- 契約の通貨（FX-112） ---------------------------------------------------------


def settlements(rows: Iterable[dict[str, Any]], trading: Collection[int]) -> Settled:
    """貿易圏の一覧 rows から、圏ごとの（決済通貨, 加盟国）。通貨を発行した国の島が trading（お金の
    経済のある島）にない圏は外す。"""
    return [(b["currency"], frozenset(b["members"])) for b in rows if b["currency"] in trading]


def settled_blocs(world: WorldState, config: GameConfig) -> Settled | None:
    """契約の通貨に選べる決済通貨を見る、今の貿易圏の写し。切り替え trade.contract_bloc_currency が
    切なら None。圏に入る・圏を作る・決済通貨を替える命令は同じ段の中で島の番号の順に片づくので、
    段の初めに 1 度だけ取り、その段の申し込みと受ける命令を全部これで見る（FX-01）。"""
    if not config.get("trade.contract_bloc_currency"):
        return None
    trading = {i for i, island in world.islands.items() if island.has_economy}
    return settlements(world.ext.get(KEY, {}).get("blocs", []), trading)


def shared_currencies(settled: Settled, a: int, b: int) -> list[int]:
    """島 a と島 b の両方が入っている貿易圏の決済通貨（番号の順。a と b の通貨は除く）。"""
    return sorted({c for c, members in settled if a in members and b in members} - {a, b})


def currency_reason(currency: int, a: int, b: int, settled: Settled | None) -> str | None:
    """島 a と島 b の契約の通貨に currency を選べないなら、そのわけ（選べるなら None）。"""
    if currency in (a, b):
        return None
    if settled is None:
        return "reason_contract_currency"
    if currency not in shared_currencies(settled, a, b):
        return "reason_contract_currency_bloc"
    return None


# --- 申し込みと返事 ---------------------------------------------------------------


def propose(
    world: WorldState,
    island: IslandState,
    payload: dict[str, Any],
    turn: int,
    settled: Settled | None = None,
) -> str | None:
    """申し込む。settled は段の初めの貿易圏の写し（settled_blocs）。省くと、通貨に選べるのは
    どちらかの国の通貨だけ。"""
    partner = payload["partner"]
    if partner == island.id or partner not in world.islands:
        return "reason_contract_partner"
    currency = payload.get("currency", island.id)
    reason = currency_reason(currency, island.id, partner, settled)
    if reason is not None:
        return reason
    if payload.get("delivery") is not None and payload["side"] == "sell":
        return "reason_contract_delivery"  # 行き先は買い手が決める
    seller, buyer = (island.id, partner) if payload["side"] == "sell" else (partner, island.id)
    contract = {
        "id": next_id(world_state(world), "contract"),
        "seller": seller,
        "buyer": buyer,
        "proposer": island.id,
        "good": payload["good"],
        "qty": round(payload["quantity"] * QUANTITY_SCALE),
        "price": payload["price"],
        "currency": currency,
        "turns": None if payload.get("indefinite") else payload["turns"],
        "indefinite": bool(payload.get("indefinite")),
        "state": PROPOSED,
        "created": turn,
        "start": 0,
        "end": 0,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": payload.get("delivery") or MARKET,
    }
    _keep_carriage(contract, payload.get("carriage"))
    contracts(world).append(contract)
    args = _args(world, contract)
    if contract["indefinite"]:  # 期間も知らせる（公電の約束と違う期間に気付けるように。W-395）
        args["period"] = "indefinite"
    else:
        args["turns"] = contract["turns"]
    carried = "_carried" if contract.get("carriage") == BY_SELLER else ""  # 値段は運賃込み
    island.log.append(LogEntry(f"contract_proposed{carried}", args))
    world.islands[partner].log.append(LogEntry(f"contract_offer{carried}", args))
    return None


def aid(world: WorldState, island: IslandState, payload: dict[str, Any], turn: int) -> None:
    """物の援助（フェーズ3-3）: 値段 0 の片道の契約。相手の承諾は要らず、次のターンから効く
    （届いた物は相手の島の市場に出す。どちらからでも、やめる命令でやめられる）。"""
    partner = payload["partner"]
    contract = {
        "id": next_id(world_state(world), "contract"),
        "seller": island.id,
        "buyer": partner,
        "proposer": island.id,
        "good": payload["good"],
        "qty": round(payload["quantity"] * QUANTITY_SCALE),
        "price": 0,
        "currency": island.id,
        "turns": payload["turns"],
        "state": ACTIVE,
        "created": turn,
        "start": turn + 1,
        "end": turn + 1 + payload["turns"],
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": MARKET,
        "aid": True,
    }
    contracts(world).append(contract)
    args = {**_args(world, contract), "turns": payload["turns"]}
    island.log.append(LogEntry("aid_goods_sent", args))
    world.islands[partner].log.append(LogEntry("aid_goods_received", args))


def accept(
    world: WorldState,
    island: IslandState,
    contract: dict[str, Any],
    turn: int,
    delivery: str | None = None,
    settled: Settled | None = None,
) -> str | None:
    """受ける。買い手として受けるなら、届いた物の行き先 delivery も決められる（省くと市場）。
    settled は段の初めの貿易圏の写しで、通貨がもう選べない契約は受けられない（propose と同じ）。"""
    if contract["state"] != PROPOSED:
        return "reason_contract_state"
    if (
        island.id not in (contract["seller"], contract["buyer"])
        or island.id == contract["proposer"]
    ):
        return "reason_contract_party"
    reason = currency_reason(contract["currency"], contract["seller"], contract["buyer"], settled)
    if reason is not None:
        return reason
    if delivery is not None:
        if island.id != contract["buyer"]:
            return "reason_contract_delivery"
        contract["delivery"] = delivery
    contract["state"] = ACTIVE
    contract["start"] = turn + 1
    contract["end"] = _end_after(turn, contract)
    _log_started(world, contract)
    return None


def _log_started(world: WorldState, contract: dict[str, Any]) -> None:
    args = _args(world, contract)
    for side in ("seller", "buyer"):
        island = world.islands[contract[side]]
        if island.id != contract["currency"]:
            fxrates.ensure(world, island, contract["currency"])
        island.log.append(LogEntry("contract_started", args))


def cancel(
    world: WorldState, island: IslandState, contract: dict[str, Any], turn: int, wait: int
) -> str | None:
    if island.id not in (contract["seller"], contract["buyer"]):
        return "reason_contract_party"
    if contract["state"] == PROPOSED:
        contract["state"] = ENDED
        contract["end"] = turn
        # 申し込みのうちにやめるのは、受ける側なら「断る」、出した側なら「取り下げる」（解約の
        # 申し入れの文にしない。2026-12-05、NPC ユーザーが申し込みに返事をするようになって分けた）
        kind = "contract_withdrawn" if island.id == contract["proposer"] else "contract_declined"
        args = {**_args(world, contract), "country": island.name}
        for side in ("seller", "buyer"):
            world.islands[contract[side]].log.append(LogEntry(kind, args))
        return None
    elif contract["state"] == ACTIVE:
        new_end = turn + 1 + wait
        # 早く終わらせる解約だけ、解約した島を残す（条約の見張りが読む）。
        # 無期限の契約は、やめる命令で初めて終わりのターンが決まる
        if contract["end"] is None or new_end < contract["end"]:
            contract["end"] = new_end
            contract.setdefault("cancelled_by", island.id)
            drop_changes(world, contract["id"])  # やめる契約は変えられない（FX-70）
    else:
        return "reason_contract_state"
    for side in ("seller", "buyer"):
        world.islands[contract[side]].log.append(
            LogEntry("contract_cancelled", {**_args(world, contract), "turns": wait})
        )
    return None


def add_note(
    world: WorldState, contract: dict[str, Any], island: IslandState, turn: int, text: str
) -> None:
    """命令に添えた短い文（note。申し込み・受ける・断る・条件の変更のわけ）を契約に残し、相手の
    ログに出す（2026-12-05。NPC ユーザーの返事のわけを見せる口で、遊ぶ人も同じ口で書ける）。
    残すのは新しい KEEP_NOTES 件まで。ゲームはこの文を読まない（NPC ユーザーも読まない）。"""
    text = " ".join((text or "").split())[:NOTE_MAX]
    if not text:
        return
    notes = contract.setdefault("notes", [])
    notes.append({"by": island.id, "turn": turn, "text": text})
    del notes[:-KEEP_NOTES]
    other = contract["buyer"] if island.id == contract["seller"] else contract["seller"]
    partner = world.islands.get(other)
    if partner is not None:
        args = {**_args(world, contract), "country": island.name, "note": text}
        partner.log.append(LogEntry("contract_note", args))


def set_delivery(
    world: WorldState, island: IslandState, contract: dict[str, Any], delivery: str
) -> str | None:
    """届いた物の行き先を、買い手が結んだまま替える（FX-69。相手の承諾は要らない）。

    替えたとき、その契約の海の上の荷の行き先も書き換えるので、次のターンに着く荷から効く。
    前に届いた物は動かさない。条約の契約は条約を結び直すので替えられない。"""
    if island.id != contract["buyer"]:
        return "reason_contract_delivery"
    if contract["state"] != ACTIVE:
        return "reason_contract_state"
    if contract.get("treaty") is not None:
        return "reason_contract_change"
    contract["delivery"] = delivery
    for s in world_state(world).get("shipments", []):
        if s.get("kind") == "contract" and s.get("ref") == contract["id"]:
            s["delivery"] = delivery
    for side in ("seller", "buyer"):
        world.islands[contract[side]].log.append(
            LogEntry(
                "contract_delivery_changed",
                {**_args(world, contract), "delivery": delivery},
            )
        )
    return None


def changes(world: WorldState) -> list[dict[str, Any]]:
    return world_state(world).setdefault("contract_changes", [])


def find_change(world: WorldState, change_id: int) -> dict[str, Any] | None:
    for ch in changes(world):
        if ch["id"] == change_id:
            return ch
    return None


def changes_of(world: WorldState, contract_id: int) -> list[dict[str, Any]]:
    return [ch for ch in changes(world) if ch["contract"] == contract_id]


def drop_changes(world: WorldState, contract_id: int) -> None:
    kept = [ch for ch in changes(world) if ch["contract"] != contract_id]
    if len(kept) != len(changes(world)):
        world_state(world)["contract_changes"] = kept


def _changeable(contract: dict[str, Any]) -> bool:
    """条件を変えられる契約か（物の援助・条約・入札の契約は変えられない。FX-70）。"""
    return (
        not contract.get("aid")
        and contract.get("treaty") is None
        and contract.get("tender") is None
    )


def propose_change(
    world: WorldState,
    island: IslandState,
    contract: dict[str, Any],
    payload: dict[str, Any],
    turn: int,
) -> str | None:
    """量・値段・期間・運ぶ側（SH-02）の変更の申し込み（FX-70）。変えたい項目だけ書く。何も書かなけ
    れば自分の申し込みの取り下げ。相手が受けるまで、今の条件のまま続く。"""
    if island.id not in (contract["seller"], contract["buyer"]):
        return "reason_contract_party"
    keys = ("quantity", "price", "turns", "indefinite", "carriage")
    fields = {key: payload.get(key) for key in keys}
    if all(value is None for value in fields.values()):
        kept = [
            ch
            for ch in changes(world)
            if not (ch["contract"] == contract["id"] and ch["proposer"] == island.id)
        ]
        world_state(world)["contract_changes"] = kept
        return None
    if contract["state"] != ACTIVE or not _changeable(contract):
        return "reason_contract_change"
    if contract.get("cancelled_by") is not None:
        return "reason_contract_change"  # やめる命令を出した契約は変えられない
    if fields["quantity"] is not None and fields["quantity"] <= 0:
        return "reason_contract_change"  # 量を 0 にしたいときは、やめる命令を使う
    change = {
        "id": next_id(world_state(world), "contract_change"),
        "contract": contract["id"],
        "proposer": island.id,
        "qty": round(fields["quantity"] * QUANTITY_SCALE)
        if fields["quantity"] is not None
        else None,
        "price": fields["price"],
        "turns": None if fields["indefinite"] else fields["turns"],
        "indefinite": bool(fields["indefinite"]),
        "created": turn,
        "accepted": None,
    }
    if fields["carriage"] is not None:
        change["carriage"] = fields["carriage"]
    kept = [
        ch
        for ch in changes(world)
        if not (ch["contract"] == contract["id"] and ch["proposer"] == island.id)
    ]
    kept.append(change)
    world_state(world)["contract_changes"] = kept
    for side in ("seller", "buyer"):
        world.islands[contract[side]].log.append(
            LogEntry("contract_change_proposed", change_args(world, contract, change))
        )
    return None


def accept_change(
    world: WorldState, island: IslandState, change: dict[str, Any], turn: int
) -> str | None:
    """変更の申し込みを受ける（FX-70）。効かせるのは受けたターンの履行の後（close）で、
    それまでは前の条件のまま。どちらかの申し込みが受けられると、両方の申し込みが消える。"""
    contract = find(world, change["contract"])
    if contract is None:
        return "reason_contract_unknown"
    if change.get("accepted") is not None:  # もう受けた変更は返事待ちでない（W-428）
        return "reason_contract_change_unknown"
    if island.id not in (contract["seller"], contract["buyer"]) or island.id == change["proposer"]:
        return "reason_contract_party"
    if (
        contract["state"] != ACTIVE
        or not _changeable(contract)
        or contract.get("cancelled_by") is not None
    ):
        return "reason_contract_change"
    change["accepted"] = turn
    kept = [
        ch
        for ch in changes(world)
        if not (ch["contract"] == contract["id"] and ch["id"] != change["id"])
    ]
    world_state(world)["contract_changes"] = kept
    for side in ("seller", "buyer"):
        world.islands[contract[side]].log.append(
            LogEntry("contract_change_accepted", change_args(world, contract, change))
        )
    return None


def refuse_change(world: WorldState, island: IslandState, change: dict[str, Any]) -> str | None:
    """相手の変更の申し込みを断る（FX-119。公開世界の掲示板 t/25 #200）。申し込みはすぐ消え、契約は
    今の条件のまま続く。断ったことは両方の国のログに残す。"""
    contract = find(world, change["contract"])
    if contract is None or change.get("accepted") is not None:  # 受けた変更は返事待ちでない
        return "reason_contract_change_unknown"
    if island.id not in (contract["seller"], contract["buyer"]):
        return "reason_contract_party"
    if island.id == change["proposer"]:
        return "reason_contract_change_own"  # 自分の申し込みは、取り下げる（propose_change）
    _drop_change(world, change)
    args = {**change_args(world, contract, change), "country": island.name}
    for side in ("seller", "buyer"):
        party = world.islands.get(contract[side])
        if party is not None:
            party.log.append(LogEntry("contract_change_declined", args))
    return None


def _drop_change(world: WorldState, change: dict[str, Any]) -> None:
    kept = [ch for ch in changes(world) if ch["id"] != change["id"]]
    world_state(world)["contract_changes"] = kept


def void_change(world: WorldState, change: dict[str, Any]) -> None:
    """同じターンに両方の国が相手の申し込みを受けたとき、その申し込みを効かせず消す（FX-70）。"""
    contract = find(world, change["contract"])
    _drop_change(world, change)
    if contract is None:
        return
    for side in ("seller", "buyer"):
        island = world.islands.get(contract[side])
        if island is not None:
            island.log.append(
                LogEntry("contract_change_voided", change_args(world, contract, change))
            )


def _changed_terms(change: dict[str, Any], turn: int) -> dict[str, Any]:
    """ターン turn に受けた変更で替わる契約の項目（量・値段・期間・運ぶ側。新しい期間は次のターンか
    ら数え直す）。"""
    out: dict[str, Any] = {}
    if change["qty"] is not None:
        out["qty"] = change["qty"]
    if change["price"] is not None:
        out["price"] = change["price"]
    if change["indefinite"]:
        out.update(turns=None, indefinite=True, end=None)
    elif change["turns"] is not None:
        out.update(turns=change["turns"], indefinite=False, end=turn + 1 + change["turns"])
    if change.get("carriage") is not None:
        out["carriage"] = change["carriage"]
    return out


def next_turn_terms(world: WorldState, c: dict[str, Any], turn: int) -> dict[str, Any] | None:
    """契約 c が次のターン（turn + 1）にも効くなら、そのときの条件（このターンに受けた条件の変更は
    ターンの終わりの close で効くので、先に当てた写し。受けた変更がなければ c そのもの）。効かない
    （このターンで終わる・申し込みのまま・終わった・国の島が消えた）なら None。留守を預かる政府の
    返事（FX-100）が、受ける契約（次のターンから効く）と重なる契約と払いを数えるのに使う。"""
    if c["state"] == ACTIVE and _changeable(c):
        for ch in changes(world):
            if ch["contract"] == c["id"] and ch.get("accepted") is not None:
                c = {**c, **_changed_terms(ch, turn)}
                break
    return c if _effective(world, c, turn + 1) else None


def _apply_change(
    world: WorldState, contract: dict[str, Any], change: dict[str, Any], turn: int
) -> None:
    """受けた変更を効かせる（受けたターンの終わりに、満期を見る前に呼ぶ）。新しい期間は
    次のターンから数え直す。"""
    before = contract.get("carriage")
    contract.update(_changed_terms(change, turn))
    _keep_carriage(contract, contract.get("carriage"))
    if contract.get("carriage") != before:
        contract.pop(FREIGHT_LOG, None)  # 運賃の記録は、前に運んでいた国の自分の船を除いた物
        contract.pop(SHIP_CALL, None)  # 船を手配する国が替わる
    for side in ("seller", "buyer"):
        island = world.islands.get(contract[side])
        if island is not None:
            island.log.append(LogEntry("contract_changed", change_args(world, contract, change)))


def change_args(world: WorldState, c: dict[str, Any], ch: dict[str, Any]) -> dict[str, Any]:
    """変更の申し込みのログの引数（変える項目だけ、遊び手の単位で出す）。"""
    args: dict[str, Any] = {**_args(world, c), "change": ch["id"]}
    proposer = world.islands.get(ch["proposer"])
    args["proposer"] = proposer.name if proposer is not None else str(ch["proposer"])
    # 変える項目だけ出す（契約の今の量・値段と取り違えないよう、変えない項目は外す）
    if ch["qty"] is not None:
        args["amount"] = from_milli(ch["qty"])
    else:
        args.pop("amount", None)
    if ch["price"] is not None:
        args["price"] = ch["price"]
    else:
        args.pop("price", None)
    if ch["indefinite"]:
        args["period"] = "indefinite"
    elif ch["turns"] is not None:
        args["turns"] = ch["turns"]
    if ch.get("carriage") is not None:
        args["carriage"] = ch["carriage"]
    return args


def start_from_treaty(
    world: WorldState, treaty: dict[str, Any], clause: dict[str, Any], turn: int
) -> dict[str, Any]:
    """条約の契約の条項で、契約を始める（相手の承諾は条約の署名で済んでいる。次のターンから効く）。"""
    contract = {
        "id": next_id(world_state(world), "contract"),
        "seller": clause["seller"],
        "buyer": clause["buyer"],
        "proposer": treaty["proposer"],
        "good": clause["good"],
        "qty": round(clause["quantity"] * QUANTITY_SCALE),
        "price": clause["price"],
        "currency": clause["currency"],
        "turns": clause["turns"],
        "state": ACTIVE,
        "created": turn,
        "start": turn + 1,
        "end": turn + 1 + clause["turns"],
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": clause["delivery"],
        "treaty": treaty["id"],
    }
    _keep_carriage(contract, clause.get("carriage"))
    contracts(world).append(contract)
    _log_started(world, contract)
    return contract


def start_from_tender(
    world: WorldState, tender: dict[str, Any], seller: int, price: int, turn: int
) -> dict[str, Any]:
    """入札（W-268、FX-71）を落とした国と、その値段で契約を始める（出した国が買い手、通貨は出した
    国の通貨。次のターンから効く）。条件は変えられない（FX-70）。"""
    contract = {
        "id": next_id(world_state(world), "contract"),
        "seller": seller,
        "buyer": tender["buyer"],
        "proposer": tender["buyer"],
        "good": tender["good"],
        "qty": tender["qty"],
        "price": price,
        "currency": tender["buyer"],
        "turns": tender["turns"],
        "indefinite": False,
        "state": ACTIVE,
        "created": turn,
        "start": turn + 1,
        "end": turn + 1 + tender["turns"],
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": tender.get("delivery") or MARKET,
        "tender": tender["id"],
    }
    _keep_carriage(contract, tender.get("carriage"))
    contracts(world).append(contract)
    _log_started(world, contract)
    return contract


def close(world: WorldState, turn: int) -> None:
    """期間の終わった契約を終わりにし、終わってしばらくたった契約を消す。当事者か通貨を発行した国の
    島が世界から消えた有効な契約も終わりにする（無期限の契約が残り続けないように。FX-68・FX-112）。"""
    # 受けた変更は、受けたターンの履行が前の条件で済んだ後に、満期を見る前に効かせる（FX-70）
    for ch in list(changes(world)):
        if ch.get("accepted") is None:
            continue
        contract = find(world, ch["contract"])
        kept = [x for x in changes(world) if x["id"] != ch["id"]]
        world_state(world)["contract_changes"] = kept
        if contract is None or _missing(world, contract):
            continue  # 国の島が消えた契約は、この後で終える
        if contract["state"] == ACTIVE and _changeable(contract):
            _apply_change(world, contract, ch, turn)
    # 受けられなかった変更の申し込みは 12 ターンか契約の終わりで消す（FX-70）
    live = {c["id"] for c in contracts(world) if c["state"] == ACTIVE}
    world_state(world)["contract_changes"] = [
        ch for ch in changes(world) if ch["contract"] in live and turn - ch["created"] < KEEP_ENDED
    ]
    keep = []
    for c in contracts(world):
        gone = _missing(world, c)
        if c["state"] == ACTIVE and gone and (c["end"] is None or turn + 1 < c["end"]):
            c["end"] = turn + 1
        if c["state"] == ACTIVE and c["end"] is not None and turn + 1 >= c["end"]:
            c["state"] = ENDED
            for side in ("seller", "buyer"):
                island = world.islands.get(c[side])
                if island is not None:
                    island.log.append(LogEntry("contract_ended", _args(world, c)))
        if c["state"] == PROPOSED and turn - c["created"] >= KEEP_ENDED:
            c["state"] = ENDED
            c["end"] = turn
        if c["state"] == ENDED and turn - c["end"] >= KEEP_ENDED:
            continue
        keep.append(c)
    world_state(world)["contracts"] = keep


def _args(world: WorldState, c: dict[str, Any]) -> dict[str, Any]:
    def name(island_id: int) -> str:
        island = world.islands.get(island_id)
        return island.name if island is not None else str(island_id)

    return {
        "contract": c["id"],
        "seller": name(c["seller"]),
        "buyer": name(c["buyer"]),
        "good": c["good"],
        "amount": from_milli(c["qty"]),
        "price": c["price"],
        "currency": currency_label(world, c["currency"]),
    }


def short_args(
    world: WorldState,
    c: dict[str, Any],
    missing: int,
    why: str,
    fx: dict[str, int] | None = None,
    by: int | None = None,
) -> dict[str, Any]:
    """不足のログの引数。外貨を買えなかった（why が fx）ときは、fx（このターンの契約の通貨の払い
    に要った額 need・政府の手持ち had・中央銀行から受け取った分 reserve・為替の市場で買えた分
    market・足りない分 short）をわけの文に入れる（文の種類 contract_short_fx_bought）。
    市場で買えた分が 0 のとき（売り手がいない）は、為替介入を勧める一文のない文にする
    （contract_short_fx_bought_no_market。介入は市場の売りを買う仕組みなので、売り手が
    いなければ介入でも買えない）。by は、お金の足りなかった国（SH-03。売り手が運ぶ契約の運賃を、
    売り手が払えなかった時の文）。"""
    args = {**_args(world, c), "missing": from_milli(missing), "reason": f"contract_short_{why}"}
    if by == c["seller"] and why in ("fx", "freight"):
        args["reason"] += "_seller"
        if why == "fx" and fx is not None:
            args["reason"] += "_bought"
            args["reason_args"] = {"currency": currency_label(world, c["currency"]), **fx}
        return args
    if why == "fx" and fx is not None:
        args["reason"] = (
            "contract_short_fx_bought_no_market"
            if fx.get("market", 0) == 0
            else "contract_short_fx_bought"
        )
        args["reason_args"] = {"currency": currency_label(world, c["currency"]), **fx}
    return args
