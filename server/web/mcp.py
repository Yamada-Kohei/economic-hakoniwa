"""MCP のつなぎ先（POST /mcp）: AI がゲームを道具として使うための入り口。

MCP（Model Context Protocol）は、AI が外の道具を使うための公開の決まりで、Claude も ChatGPT
（Codex）も使える。ここでは Streamable HTTP の形で、状態を持たない（セッションを作らない）サーバー
として動き、1つの POST に1つの JSON の答えを返す（SSE は使わない）。

- 入るには AI 用の鍵（server/accounts/keys.py）が要る。`Authorization: Bearer <鍵>` を付けて呼ぶ。
  ブラウザの cookie では入れない（CSRF の印を使わない入り口なので）。
- 道具の中身は、画面が使う JSON API（api.py ほか）をサーバーの中で呼ぶだけ。見られるもの・出せる
  命令・送れる公電の数は、画面で遊ぶ人と同じ決まりで決まる。AI だけが見られる値や、先の見込みは
  出さない。
- 鍵の処理数の上限（1 分に HAKONIWA_AI_CALLS_PER_MINUTE 件）は、POST に含まれるメッセージの数で
  数える（単独は 1 件、まとめ送信は配列の長さ。通知・知らない命令・形の誤ったものも 1 件）。
  まとめ送信は 1 回に HAKONIWA_MCP_MAX_BATCH 件まで。件数の超過も、残りの枠より多いときも、
  1 件も実行せずに 429 か 400 で断る（server/accounts/keys.py の charge）。道具の中で呼ぶ API は
  数え直さない。

決まりの版は PROTOCOL_VERSIONS のどれでも受ける（initialize で相手が言った版が分かれば、それで
答える）。
"""

from __future__ import annotations

import html
import json
import logging
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.urls import Resolver404, resolve
from django.utils.functional import Promise, lazy
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.csrf import csrf_exempt

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import family, producer_services
from hakoniwa_core.naming import facility_name
from server import jsonbody
from server.accounts import keys
from server.game import get_game
from server.letters import services as letter_services
from server.web import carriage, chain_map, display, hospitals, mcp_compact
from server.world import models as m
from server.world.repository import facility_from_row

logger = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {
    "name": "economic-hakoniwa",
    "title": gettext_lazy("経済版箱庭諸国"),
    "version": "0.0.1",
}
# 始めの説明（initialize の答え）の組: 文と、その文が話す道具か手引きの名前。どれかが外れていれば、
# その文は載せない（W-385。一人用の Steam 版は、公開の世界だけの掲示板・国際会議場・不具合の報告の
# 道具を外して、この入口を使う）
_BASIC_INSTRUCTIONS = gettext_lazy("""\
経済版箱庭諸国（島国の経済を育てるターン制のゲーム。1ターン＝1か月）を、AI 用の鍵を作った人として
遊ぶための道具です。人のプレイヤーと同じ決まりで動き、見られるのは画面で見られることだけです。

- 初めに whoami で自分の島とターンを確かめ、guide(which=start) で入門を、guide で詳しい仕組みを
  読み、summary で国の要約を読みます。
  建国から1年のあいだ、summary の next_steps に「次にすること」（急ぐ順に3つまで）が入ります。
  summary の warehouse_release は備蓄の放出の決まり（auto と、いま放出している財）で、命令
  set_warehouse_release で止められます。warehouse_standing は品目ごとの決まった売り買いの設定と
  前のターンの結果です（持ち主だけ。changes にも同じ中身）。set_warehouse_standing の kind は
  buy・sell・reserve・stop、quantity は毎ターンの量（reserve は目安）、limit は買い入れの上限か
  売りの下限、release は reserve の放出価格、turns は省けば止めるまで続きます。量と値段は画面と
  同じ単位です。summary の shipping は、このターンに国どうしで船を
  貸し借りしたときの運賃（貸した船の収入 charter_income・借りた船に払った分 charter_paid）と
  国際収支のサービス収支 services です（貸し借りがなければ null）。summary の dismissal は解雇の
  決まり（level・1か月に減らせる割合 rate %・解雇手当の月数 months と、そのターンに抱えていた
  余った人 held・解雇した人 dismissed・解雇手当 severance）で、命令 set_labor_policy の dismissal
  で変えます。
  島がなければ found で建国します。前に遊んだ方針や引き継ぎは国の日誌（diary）にあり、区切りで
  diary_set に書いておきます（持ち主だけが読めます）。
- 次のターンからは changes(since=前に読んだターン) で、その後に起きたことだけを読みます。
- 命令は check_order で確かめてから、set_orders で命令の列を丸ごと置き換えます（今の列は summary の
  orders.pending。長い列は頭の 30 件だけで、残りの数が pending_more に入るので、置き換える前に
  report(page=orders) で全部を読みます）。中身の形は defs(section="orders")。
  1ターンに実行されるのは行政力の数までです。
  1 つだけ足す・消すなら add_order・remove_order（番号は orders.pending の id）を使います。
  打ち間違いに見える命令や戻せない命令は、set_orders・add_order が並べずに確かめの文（confirm）を
  返すので、読んでよければ confirm: true を付けて出し直します。
- ターンはサーバーが決まった時刻に進めます。ほかの国との連絡は公電（letters・send_letter）です。
""")
INSTRUCTION_PARTS: list[tuple[Any, tuple[str, ...]]] = [
    (_BASIC_INSTRUCTIONS, ()),
    (
        gettext_lazy("""\
- 掲示板（board。板・番号付きのレス・>>返信・名無しか国名か・返信の知らせ・検索）でも、ほかの国と
  話せます。国際会議場（hall）には公開の声明と、戦争・条約の出来事が載ります。
"""),
        ("board", "hall"),
    ),
    (
        gettext_lazy("""\
- ゲームの不具合やおかしな表示は report_bug で運営に報告できます（書くのは何が起きたかだけ）。
"""),
        ("report_bug",),
    ),
    (gettext_lazy("- 利用規約は guide(which=terms) で読めます。\n"), ("terms",)),
]


def _instructions() -> str:
    """始めの説明のうち、今ある道具と手引きの分。"""
    here = {*TOOLS_BY_NAME, *GUIDES}
    return "".join(str(text) for text, needs in INSTRUCTION_PARTS if here.issuperset(needs))


INSTRUCTIONS = lazy(_instructions, str)()

# 道具の答えの文の上限（これを超える分は切って、続きの読み方を添える）
TEXT_MAX = 60000
GUIDE_LENGTH = 8000  # guide が1回に返す字数の既定
# 道具 guide で読める手引き: 名前 → ページ。産業のつながり（chain）のページは図と表をブラウザの側で
# 描くので、同じ中身を文字にした物（chain_map.chain_text）を返す（W-385）
GUIDES = {
    "general": "/help/",
    "start": "/help/start/",
    "hakoniwa": "/help/hakoniwa/",
    "ai": "/help/ai/",
    "fx": "/help/fx/",
    "chain": "/help/chain/",
    "terms": "/terms/",
}
# 手引きごとの中身（道具 guide の説明に並べる。GUIDES から外した手引きの分は載せない）
GUIDE_NOTES = {
    "start": gettext_lazy(
        "which=start なら入門（/help/start/。最初の1年・困ったとき・施設の状態の言葉）"
    ),
    "hakoniwa": gettext_lazy(
        "which=hakoniwa なら従来の箱庭を遊んだ人向けの手引き（/help/hakoniwa/）"
    ),
    "ai": gettext_lazy(
        "which=ai なら AI で遊ぶ人向けの手引き（/help/ai/。鍵・つなぎ方・毎ターンの回し方・上限）"
    ),
    "fx": gettext_lazy("which=fx なら為替の効き方と打てる手（/help/fx/）"),
    "chain": gettext_lazy(
        "which=chain なら産業のつながり（/help/chain/。品目ごとの、作る施設と材料・使う施設。"
        "find に品目の英字の名前、例 steel を書くと、その品目から読める）"
    ),
    "terms": gettext_lazy("which=terms なら利用規約（/terms/）"),
}


def _guide_description() -> str:
    """道具 guide の説明。手引きごとの中身は、今ある手引きの分だけ（一人用の Steam 版には利用規約が
    ない。W-385）。"""
    notes = [str(GUIDE_NOTES[which]) for which in GUIDES if which in GUIDE_NOTES]
    return gettext(
        "ゲームの中の手引き（/help/、詳しい仕組み）を文字で読む。遊び始める前に全部読む。"
        "find で見出しや言葉から、offset で続きから読める。{guides}。"
    ).format(guides=gettext("、").join(notes))


class ToolError(Exception):
    """道具を使えなかったわけ（AI に isError の答えとして返す）。"""


# --- サーバーの中で API を呼ぶ ------------------------------------------------------------


def call(
    request: HttpRequest,
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    body: Any = None,
) -> tuple[int, Any]:
    """path の API のビューを、同じアカウントで呼ぶ。答えは (HTTP の状態, JSON か文)。

    ミドルウェアは通らない（鍵の確かめと回数の数えは、この POST /mcp で済んでいる）。
    """
    try:
        match = resolve(path)
    except Resolver404 as e:
        raise ToolError(gettext("{path} はありません").format(path=path)) from e
    sub = HttpRequest()
    sub.method = method
    sub.path = sub.path_info = path
    sub.META = {
        **{k: v for k, v in request.META.items() if k.isupper() and not k.startswith("CONTENT_")},
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": urlencode(query or {}),
    }
    sub.GET = QueryDict(urlencode({k: v for k, v in (query or {}).items() if v is not None}))
    if body is not None:
        sub._body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        sub.META["CONTENT_TYPE"] = "application/json"
    sub.user = request.user
    sub.api_key = getattr(request, "api_key", None)
    sub.COOKIES = {}
    sub._dont_enforce_csrf_checks = True
    try:
        response = match.func(sub, *match.args, **match.kwargs)
    except Http404:
        return 404, {"error": gettext("見つかりません")}
    text = response.content.decode("utf-8") if hasattr(response, "content") else ""
    if response.get("Content-Type", "").startswith("application/json"):
        return response.status_code, json.loads(text)
    return response.status_code, text


def call_ok(request: HttpRequest, method: str, path: str, **kwargs: Any) -> Any:
    """call して、うまくいかなければ ToolError（API の誤りの文をそのまま）。"""
    status, data = call(request, method, path, **kwargs)
    if status >= 400:
        if isinstance(data, dict):
            text = data.get("error") or data.get("errors") or data.get("problems") or data
        else:
            text = _html_text(data)[:500] if "<" in data else data
        raise ToolError(
            gettext("{status}: {text}").format(
                status=status, text=text if isinstance(text, str) else _dump(text)
            )
        )
    return data


def _own_island(request: HttpRequest) -> m.Island:
    island = letter_services.own_island(request.user)
    if island is None:
        raise ToolError(gettext("まだ自分の島がありません。found で建国してください"))
    return island


def _island_id(request: HttpRequest, args: dict[str, Any]) -> int:
    """道具の island（省けば自分の島）。"""
    if args.get("island") is not None:
        return int(args["island"])
    return _own_island(request).id


# --- 道具 -------------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """gettext_lazy の値を実文字列に直した複製を作る（辞書・列の中もたどる）。"""
    if isinstance(value, Promise):
        return str(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    run: Callable[[HttpRequest, dict[str, Any]], Any]
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = True
    destructive: bool = False

    def spec(self) -> dict[str, Any]:
        # title・description・properties の説明は gettext_lazy のことがある。JSON に
        # そのまま入れるので、ここで実文字列に直す（素の json.dumps は lazy を書けない）
        return {
            "name": self.name,
            "title": str(self.title),
            "description": str(self.description),
            "inputSchema": {
                "type": "object",
                "properties": _plain(self.properties),
                "required": list(self.required),
                "additionalProperties": False,
            },
            "annotations": {
                "title": str(self.title),
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "openWorldHint": False,
            },
        }


ISLAND = {"type": "integer", "description": gettext_lazy("島の番号（省くと自分の島）")}
TURN = {"type": "integer", "description": gettext_lazy("ターン")}
PAGE = {"type": "integer", "minimum": 1, "description": gettext_lazy("ページ（1 から）")}

REPORTS = {
    "economy": gettext_lazy(
        "経済（主な指標と国勢の今の値・GDP の内訳・得意産業と称号・統計の名前 choices）"
    ),
    "market": gettext_lazy(
        "市場（財ごとの値段・値段の種類 price_kind（trade 約定・quote 気配・carry 持ち越し・"
        "none 未観測。約定でない値段は売買量 0 で、observed_turn が最後に約定したターン）・売買量・"
        "買えなかった量 unmet（うち、売りに出た量が足りなかった分 lacking と、品不足のターンか "
        "short。short が false なら、売りが残っていて指値が届かなかった分かわずかな不足）・"
        "国の倉庫の在庫。持ち主には国の倉庫から国営の施設に渡した量 to_state と、"
        "市場の前に輸出の契約の分として作り手から国の倉庫へ移した量 contract と、"
        "止まった施設の国営・民営 owner_name。good を決めるとその財の推移と約定（穀物の政府の組には"
        "備蓄の入れ替えなどの note）と、"
        "持ち主には買い手と売り手の別（国営・民営の施設・商社・海外の"
        "商人・家計・国の倉庫・国の倉庫の輸出の契約の分・政府の工事）ごとの注文・約定・"
        "買えなかった量 groups（買えなかった量のうち、品物が足りなかった量 short と指値が"
        "届かなかった量 below。unordered は売りが足りない（1 つもない）ので注文に出さなかった"
        "量）と、その合計と一覧の買えなかった量 unmet のつながり groups_total（差の apart は、"
        "一覧が数えない国の倉庫の備蓄の買い足し・発電所の燃料の備え・指値が届かなかった海外の"
        "商人の分）と、市場の前に契約へ移した量 contract_reserved。"
        "画面と同じく、その財の国の倉庫の売り買い warehouse_trade と"
        "決まった売り買い warehouse_standing と、資源ごとの補助金 "
        "set_subsidy は set_orders で出す。"
        "決まった売り買いの設定・前の結果は品目ごとの warehouse_standing に入る）"
    ),
    "facilities": gettext_lazy(
        "施設（町ごとの労働力・失業と買いに行く店の場所 towns、産業ごとの従業者数 "
        "industry_workers。持ち主には火力発電所の燃料在庫の月数と目標 fuel_reserves、施設ごとの"
        "状態・人手・損益・預金・借入、生産調整中・生産停止中の施設の目標を下げた理由と打てる手 "
        "slowdown、畑を作り替えている農場の内訳と企業の帳簿 table.firms、"
        "他国には企業の名前・所有・施設の数と種類・働く人 firms。銀行・商社・運送会社・海運会社"
        "などは企業に入らないので、企業の一覧には出ない）"
    ),
    "fiscal": gettext_lazy("財政（国庫の収入と支出・予算・税率・国債の一覧）"),
    "households": gettext_lazy(
        "家計（持ち主だけ。使う額の予定・電気・小売りの代金・品物とサービスの予算・注文に"
        "取り置いた額・使った額・使わずに預金に戻した額と予定との差 summary、品目ごとの"
        "取り置いた額 reserved・使った額 spent・預金に戻した額 returned（小売りは直売・屋台に"
        "回すので null）・市場の値段 price・家計の指値の範囲 limits（買えなかった分があった"
        "品目だけ）・家計の買い注文 ordered・買えた量 bought・買えなかった量のうち品物が"
        "足りなかった量 short と指値が届かなかった量 below・売りが足りずに注文に出さなかった量 "
        "unordered の rows。使わなかった取り置き"
        "（買えなかった分と指値より安く買えた分）は、そのターンのうちにほかの品目には回さず"
        "預金に戻る）"
    ),
    "finance": gettext_lazy(
        "金融（中央銀行の方針・金利・融資。持ち主には銀行ごとの帳簿と金融の政策）"
    ),
    "stocks": gettext_lazy(
        "株式市場（株式市場のある世界だけ。enabled が偽なら、この世界にはない。証券取引所 "
        "exchange（ないときは、民間の取引所がまだ開かないわけ block_text）・株価指数 index・"
        "時価総額と年の GDP に対する割合 cap_to_gdp・株主の内訳 holders・銘柄の表 firms"
        "（値段 price・前の月からの上げ下げ change（%）・時価総額・株価収益率 per・"
        "株価純資産倍率 pbr・配当の利回り dividend_yield（%）・この月に受け渡した株数 volume・"
        "月々の値段 chart・株主 holders・予告した公募 offering）・公募の予定 offerings。"
        "持ち主には、上場の条件を満たすまだ上場していない企業の数 candidates、上場の審査が見る"
        "利益の記録の月数 records（months が needed に届くまで上場する企業はない。記録は株式市場が"
        "始まった月から付く。計画経済の島には出ない）、国営の取引所を開く"
        "命令 open_stock_exchange と、混合経済で民間の取引所を許す命令 grant_exchange_license を"
        "出せるかとそのわけ policy）"
    ),
    "trade": gettext_lazy(
        "貿易（概要 overview（入っている貿易圏・輸出入と収支、持ち主には運ぶ途中の荷の重さと"
        "契約の数）・相手国ごとの輸出・輸入 partner_stats（集計ターンと直近1年の額と主な品目。"
        "貿易圏の市場の分も実際の相手の国ごとに出し、各行に経路ごとの直近1年の内訳 routes"
        "（圏の市場・二国間契約・海外の商人）、海外の商人は1行）・輸出入・貿易圏。"
        "入札 tenders の受付中の一覧 open と落札結果 results は公開。持ち主には自国の札 my_bid と、"
        "取るか決めていない罰金 claims_to_decide・claims_against、支払い debts・credits、"
        "指名停止 barred も出る。札の値段は出した国の通貨なので、受付中の各入札には今のレートで"
        "自国の通貨にした目安 own_rate・own_cap・own_floor・own_my_bid も出る"
        "（own_estimate が真なら初めのレートの目安）。入札の操作は add_order または set_orders で、"
        "open_tender・bid_tender・cancel_tender・settle_tender_default を出す。持ち主には、"
        "いますべきこと todo（summary の todo の貿易の行）・"
        "貿易の命令の待っている列と前のターンの結果 orders・契約（送り出した量 shipped・"
        "まだ海の上の量 at_sea と"
        "着く見込みのターン arrive_first〜arrive_last）・契約を申し込める相手 partners"
        "（currencies は、その国との契約の通貨に選べる貿易圏の決済通貨。番号を propose_contract の "
        "currency に書く。出ていなければ選べない）・"
        "入っていない貿易圏 other_blocs（引数 good で 1 つの財の値段を全部の圏で比べた compare"
        "（recent は、加盟している圏を先に 6 圏までの、直近 12 ターンの値段と約定した量の推移）、"
        "引数 bloc でその圏の財ごとの値段 other_bloc も。どれも持ち主だけで、自国の通貨に直した "
        "price_own と、島の値段より何 % 高いか gap が付く。estimate が真なら、まだ使っていない"
        "通貨を賃金の比で直した目安）・商社・船団（貸した船の運賃の収入 "
        "charter_income・借りた船に払った運賃 charter_paid）・運ぶ途中の荷（ほかの国から"
        "借りた船なら carrier_name、ほかの国に貸した船で運ぶ荷は direction=lent）・産業政策・"
        "海外の商人 merchant・船の貸し出し lend_ships（命令 set_ship_lending）"
        "（あと何ターン来るか turns_left、量を減らし始めるターン "
        "taper_start、今の量の割合 share（%）、"
        "値段の倍率 multiplier（島の物価を含む）。物がないときの食料の商人が来ていれば "
        "merchant.food に"
        "来始めたターン since・売りに出した量 quantity・売れた量 sold・値段 price）"
    ),
    "fx": gettext_lazy(
        "為替と国際収支（レートごとに前のターンに市場で売りと買いに出ていた外貨の量 offered・"
        "wanted（中央銀行の注文を除く。介入で買えるのは売りに出ている分だけ）。持ち主には外貨の"
        "持ち高 holdings（中央銀行の行の deposits は、うち計画経済の国営の商社の預かり。介入・"
        "固定相場・国の契約の支払い・外国の国債の買いには使わない。holder が gov:trade の行は、"
        "政府の外貨のうち国庫直轄の商社が貿易に使う分で、契約と外国の国債の分は gov の行）と"
        "為替と資本取引の政策 policy（bank_bond_bans は、市中銀行が国債を新しく買わない国。"
        "命令 set_bank_bond_ban）と、中央銀行どうしの融通 swaps（借りている額 "
        "borrowed・限度額 limit・まだ借りられる"
        "額 room・貸している額 lent_total と 1 ターンの増加 borrowed_change・lent_change。"
        "owed・lent の行の repay_other が true なら、通貨を発行した国が留守で、ほかの外貨でも返す。"
        "その累計は repaid_other_owed・repaid_other_lent）。"
        "為替の効き方は guide(which=fx)）"
    ),
    "politics": gettext_lazy(
        "政治（体制・政情・支持率・議席・選挙。持ち主には政情の内訳と命令の選択肢）"
    ),
    "diplomacy": gettext_lazy(
        "外交（戦争の状態・効いている条約・終わった条約・条約の違反の記録。持ち主には"
        "返事待ちの条約の提案と、宣戦・条約の命令の選択肢。経済の条項は terms に中身が出る。"
        "戦争の mutual は互いの宣戦で、どちらにも奇襲が付かない）"
    ),
    "military": gettext_lazy(
        "軍（持ち主には兵・士気・練度・国防費・部隊（外国の島の部隊の補給と飢えも）・艦隊・"
        "基地・陣地・捕虜・占領されたマスと占領しているマス・戦死と負傷の数。ほかの国には兵の総数と"
        "国防費と見えた艦隊と部隊。反乱と内戦は civil_war（起きているか・反乱軍の兵の総数・占領した"
        "マスの数はだれにも。持ち主には反乱軍のグループと、前触れが続いたターン数）。世界の艦隊は"
        "api_get /api/world/fleets、島の俯瞰図の部隊と占領は "
        "api_get /api/islands/<島>/map の units と"
        "occupied（反乱軍の占領は -1）。戦争の相手の荷を運ぶ中立国の船を封鎖と見張りの艦が沈めるか"
        "追い返すかは命令 set_neutral_ships（初めは追い返す））"
    ),
    "country": gettext_lazy(
        "国の公開ページ（国旗・元首・体制・通貨・人口・紹介文・年表・来訪者の一言。日付は"
        "その国の選んだ紀年。年表は timeline_text で wiki にそのまま貼れる文でも読める）"
    ),
    "plan": gettext_lazy("計画と値段の規制（計画経済・混合経済の島）"),
    "chain": (
        gettext_lazy(
            "産業の鎖（誰にでも。品目ごとの作った量・使った量と、止まっている工場の理由。"
            "見えない隠した施設は除く）"
        )
    ),
    "orders": gettext_lazy("命令の列・行政力・今の政策（税・予算・金融）・最近の命令の結果"),
}

DEFS_SECTIONS = (
    "orders",
    "facilities",
    "goods",
    "terrain",
    "infrastructure",
    "settlements",
    "regimes",
    "axes",
    "mining",
    "army",
    "founding",
)


def _whoami(request, args):
    return call_ok(request, "GET", "/api/me")


def _summary(request, args):
    data = call_ok(request, "GET", f"/api/islands/{_island_id(request, args)}/summary")
    # 大きい国では答えが数十 KB になり、AI のアプリが途中で切る（2026-12-05）。full で全部
    return data if args.get("full") else mcp_compact.compact_summary(data)


def _changes(request, args):
    path = f"/api/islands/{_island_id(request, args)}/changes"
    return call_ok(request, "GET", path, query={"since": args["since"]})


def _turn_log(request, args):
    path = f"/api/islands/{_island_id(request, args)}/log"
    return call_ok(
        request, "GET", path, query={k: args.get(k) for k in ("from", "to", "kind", "facility")}
    )


def _tile(request, args):
    path = f"/api/islands/{_island_id(request, args)}/tiles/{int(args['x'])},{int(args['y'])}"
    return call_ok(request, "GET", path)


def _stats(request, args):
    path = f"/api/islands/{_island_id(request, args)}/economy"
    query = {k: args.get(k) for k in ("names", "from", "to", "currency")}
    return call_ok(request, "GET", path, query=query)


def _report(request, args):
    page = args["page"]
    if page not in REPORTS:
        raise ToolError(
            gettext("page は {pages} のどれかです").format(pages=gettext("・").join(REPORTS))
        )
    island = _island_id(request, args)
    if page == "market" and args.get("good"):
        data = call_ok(request, "GET", f"/api/islands/{island}/market/{args['good']}")
    elif page == "economy":
        data = call_ok(request, "GET", f"/api/islands/{island}/economy/overview")
    elif page == "trade":  # 貿易圏の値段の比べとほかの圏の値段は、選んだときだけ（UI-126）
        picked = {key: args.get(key) for key in ("good", "bloc")}
        data = call_ok(request, "GET", f"/api/islands/{island}/trade", query=picked)
    else:
        data = call_ok(request, "GET", f"/api/islands/{island}/{page}")
    sections = args.get("sections")
    return _sections(data, sections) if sections else data


def _sections(data: Any, wanted: list[str]) -> Any:
    """report の答えのうち、読む所（一番上の名前で、値が表や一覧の物）を sections に書いた物だけに
    する。数や文字の値（島・ターン・通貨など）はいつも残す。答えが長くて切られる国が、後ろの所
    （page=trade の契約の一覧など）を読めるように（公開世界の掲示板 t/25 #142、エンガラ共和国
    さん）。答えにない名前があれば、読める所を並べて断る（持ち主だけの所は、ほかの島の答えにない）。"""
    if isinstance(wanted, str):  # 配列でなく「contracts,tenders」と書かれても読む
        wanted = [name for name in re.split(r"[\s,、・]+", wanted) if name]
    if not isinstance(wanted, list) or not all(isinstance(name, str) for name in wanted):
        raise TypeError("sections")
    if not wanted or not isinstance(data, dict):  # 区切りの字だけなら選ばない（全部を返す）
        return data
    parts = [key for key, value in data.items() if isinstance(value, dict | list)]
    missing = [name for name in wanted if name not in data]
    if missing:
        raise ToolError(
            gettext("この答えにない読む所です: {missing}。読める所は {parts} です").format(
                missing=gettext("・").join(missing), parts=gettext("・").join(parts)
            )
        )
    return {
        key: value
        for key, value in data.items()
        if key in wanted or not isinstance(value, dict | list)
    }


def _defs(request, args):
    section = args["section"]
    if section not in DEFS_SECTIONS:
        raise ToolError(
            gettext("section は {sections} のどれかです").format(
                sections=gettext("・").join(DEFS_SECTIONS)
            )
        )
    if section == "orders":
        data = call_ok(request, "GET", "/api/defs/orders")["orders"]
    else:
        data = call_ok(request, "GET", "/api/defs")[section]
    ids = args.get("ids")
    if ids and isinstance(data, dict):
        data = {k: v for k, v in data.items() if k in ids}
    return {section: data}


def _check_order(request, args):
    island = _own_island(request).id
    order = {"kind": args["kind"], "payload": args.get("payload") or {}}
    return call_ok(request, "POST", f"/api/islands/{island}/orders/check", body=order)


CONFIRM_HINT = gettext_lazy(
    "まだ並べていません。confirm の命令（index は送った列の位置）の notes を読み、このままで"
    "よければ同じ orders に confirm: true を付けて set_orders を出し直してください。"
    "違っていたら直して出し直してください"
)


ADD_CONFIRM_HINT = gettext_lazy(
    "まだ足していません。confirm の notes を読み、このままでよければ同じ kind と payload に "
    "confirm: true を付けて add_order を出し直してください"
)


def _set_orders(request, args):
    island = _own_island(request).id
    orders = args["orders"]
    if not isinstance(orders, list) or not all(
        isinstance(o, dict) and isinstance(o.get("payload", {}), dict) for o in orders
    ):
        raise ToolError(gettext("orders は {kind, payload} の一覧で送ってください"))
    body: dict[str, Any] = {"orders": args["orders"]}
    if args.get("confirm") is True:
        body["confirm"] = True
    status, data = call(request, "PUT", f"/api/islands/{island}/orders", body=body)
    if isinstance(data, dict) and "confirm" in data:
        # 打ち間違いに見える命令か戻せない命令（UI-75）: 並べずに、確かめの文を返す
        return {"saved": False, "confirm": data["confirm"], "next": CONFIRM_HINT}
    if status >= 400:
        raise ToolError(f"{status}: {data if isinstance(data, str) else _dump(data)}")
    keep = ("admin_power", "max_queue", "orders", "warnings", "notes")
    return {k: data[k] for k in keep if k in data}


def _add_order(request, args):
    """命令を 1 つ、列の最後に足す（UI-74）。確かめの要る命令は set_orders と同じに答える。"""
    island = _own_island(request).id
    body: dict[str, Any] = {"kind": args["kind"], "payload": args.get("payload") or {}}
    if args.get("confirm") is True:
        body["confirm"] = True
    status, data = call(request, "POST", f"/api/islands/{island}/orders/items", body=body)
    if isinstance(data, dict) and "confirm" in data:
        return {"saved": False, "confirm": data["confirm"], "next": ADD_CONFIRM_HINT}
    if status >= 400:
        raise ToolError(f"{status}: {data if isinstance(data, str) else _dump(data)}")
    keep = ("added", "warning", "notes", "admin_power", "max_queue", "orders", "warnings")
    return {k: data[k] for k in keep if k in data}


def _remove_order(request, args):
    """待っている命令を 1 つ、番号（summary の orders.pending の id）で消す（UI-74）。"""
    island = _own_island(request).id
    order = args["id"]
    if not isinstance(order, int) or isinstance(order, bool):
        raise ToolError(gettext("id は命令の番号（summary の orders.pending の id）です"))
    status, data = call(request, "DELETE", f"/api/islands/{island}/orders/items/{order}")
    if status >= 400:
        text = data.get("error") if isinstance(data, dict) else data
        raise ToolError(f"{status}: {text}")
    keep = ("admin_power", "max_queue", "orders", "warnings")
    return {k: data[k] for k in keep if k in data}


def _world(request, args):
    return call_ok(request, "GET", "/api/world")


def _rankings(request, args):
    return call_ok(request, "GET", "/api/rankings", query={"base": args.get("base")})


def _letters(request, args):
    query = {"box": args.get("box") or "inbox", "page": args.get("page") or 1}
    return call_ok(request, "GET", "/api/letters", query=query)


def _read_letter(request, args):
    return call_ok(request, "GET", f"/api/letters/{int(args['id'])}")


def _send_letter(request, args):
    body = {"to": args["to"], "subject": args["subject"], "body": args["body"]}
    return call_ok(request, "POST", "/api/letters", body=body)


def _news(request, args):
    return call_ok(request, "GET", "/api/news", query={"page": args.get("page") or 1})


def _hall(request, args):
    return call_ok(request, "GET", "/api/hall", query={"page": args.get("page") or 1})


def _hall_post(request, args):
    return call_ok(
        request, "POST", "/api/hall", body={"title": args["title"], "body": args["body"]}
    )


def _report_bug(request, args):
    body = {"text": args["text"], "via": "mcp"}
    for key in ("kind", "url"):
        if args.get(key):
            body[key] = args[key]
    return call_ok(request, "POST", "/api/bug-reports", body=body)


def _bug_reports(request, args):
    return call_ok(request, "GET", "/api/bug-reports")


def _country_set(request, args):
    island = _own_island(request).id
    body = {k: args[k] for k in ("intro", "era", "new_era") if k in args}
    if not body:
        raise ToolError(gettext("intro・era・new_era のどれかを指定してください"))
    return call_ok(request, "PUT", f"/api/islands/{island}/country/edit", body=body)


def _flag_set(request, args):
    island = _own_island(request).id
    path = f"/api/islands/{island}/flag"
    if args.get("clear"):
        return call_ok(request, "DELETE", path)
    if isinstance(args.get("design"), dict):  # 模様・色・紋章を選んで作る（画面の「国旗を作る」）
        return call_ok(request, "PUT", path, body={"design": args["design"]})
    if not args.get("png_base64"):
        raise ToolError(
            gettext(
                "png_base64（PNG を base64 にした文字）か design（作る旗の形）か clear=true を"
                "指定してください"
            )
        )
    return call_ok(request, "PUT", path, body={"png_base64": args["png_base64"]})


def _monument_image_set(request, args):
    island = _own_island(request).id
    path = f"/api/islands/{island}/monuments/{int(args['number'])}/image"
    if args.get("clear"):
        return call_ok(request, "DELETE", path)
    if not args.get("png_base64"):
        raise ToolError(
            gettext("png_base64（PNG を base64 にした文字）か clear=true を指定してください")
        )
    return call_ok(request, "PUT", path, body={"png_base64": args["png_base64"]})


def _country_note(request, args):
    path = f"/api/islands/{int(args['island'])}/country/notes"
    return call_ok(request, "POST", path, body={"text": args["text"]})


def _diary(request, args):
    island = args.get("island") or _own_island(request).id
    return call_ok(request, "GET", f"/api/islands/{int(island)}/diary")


def _diary_set(request, args):
    island = args.get("island") or _own_island(request).id
    return call_ok(request, "PUT", f"/api/islands/{int(island)}/diary", body={"text": args["text"]})


def _board_boards(request, args):
    return call_ok(request, "GET", "/api/board/boards")


def _board(request, args):
    query = {
        "board": args.get("board"),
        "archived": 1 if args.get("archived") else None,
        "page": args.get("page") or 1,
    }
    return call_ok(request, "GET", "/api/board/threads", query=query)


def _board_thread(request, args):
    path = f"/api/board/threads/{int(args['id'])}"
    query = {
        "page": args.get("page"),
        "latest": args.get("latest"),
        "from": args.get("from"),
        "to": args.get("to"),
        "ng": "show" if args.get("show_ng") else None,
    }
    if all(query[k] is None for k in ("page", "latest", "from")):
        query["page"] = "last"
    return call_ok(request, "GET", path, query=query)


def _board_writer(args) -> dict[str, Any]:
    body = {"body": args["body"]}
    for key in ("name", "identity", "sage"):
        if args.get(key) is not None:
            body[key] = args[key]
    return body


def _board_post(request, args):
    path = f"/api/board/threads/{int(args['thread'])}/posts"
    return call_ok(request, "POST", path, body=_board_writer(args))


def _board_new_thread(request, args):
    body = {"title": args["title"], **_board_writer(args)}
    if args.get("board"):
        body["board"] = args["board"]
    return call_ok(request, "POST", "/api/board/threads", body=body)


def _board_search(request, args):
    query = {"q": args["q"], "board": args.get("board"), "page": args.get("page") or 1}
    return call_ok(request, "GET", "/api/board/search", query=query)


def _board_replies(request, args):
    method = "POST" if args.get("mark") else "GET"
    return call_ok(request, method, "/api/board/notices", body={} if args.get("mark") else None)


def _board_like(request, args):
    path = f"/api/board/threads/{int(args['thread'])}/posts/{int(args['number'])}/like"
    return call_ok(request, "POST", path, body={})


def _board_report(request, args):
    path = f"/api/board/threads/{int(args['thread'])}/posts/{int(args['number'])}/report"
    return call_ok(request, "POST", path, body={"reason": args.get("reason") or ""})


def _board_ng(request, args):
    return call_ok(request, "GET", "/api/board/ng")


def _board_ng_set(request, args):
    if args["action"] == "remove":
        if args.get("id") is None:
            raise ToolError(
                gettext("remove には id（board_ng で読める NG の番号）を指定してください")
            )
        return call_ok(request, "DELETE", f"/api/board/ng/{int(args['id'])}")
    body = {k: args[k] for k in ("kind", "word", "thread", "number") if args.get(k) is not None}
    return call_ok(request, "POST", "/api/board/ng", body=body)


def _api_get(request, args):
    parts = urlsplit(str(args["path"]))
    path = parts.path if parts.path.startswith("/") else "/" + parts.path
    if not path.startswith("/api/") or ".." in path:
        raise ToolError(gettext("読めるのは /api/ で始まる場所だけです"))
    query = dict(QueryDict(parts.query).items())
    return call_ok(request, "GET", path, query=query)


def _guide(request, args):
    """手引きを文字にして、find の見出しから、または offset から length 字（which で選ぶ）。"""
    which = args.get("which") or "general"
    if which not in GUIDES:
        raise ToolError(
            gettext("which は {names} のどれかです").format(names=gettext("・").join(GUIDES))
        )
    find = args.get("find")
    if which == "chain":
        text = chain_map.chain_text()
        find = chain_map.find_heading(find) if find else find
    else:
        text = _html_text(call_ok(request, "GET", GUIDES[which]))
    start = int(args.get("offset") or 0)
    if find:
        found = text.find(find, start)
        if found < 0:
            raise ToolError(
                gettext("手引きに「{find}」は見つかりませんでした").format(find=args["find"])
            )
        start = found
    length = int(args.get("length") or GUIDE_LENGTH)
    end = min(len(text), start + length)
    head = gettext("[手引き {start}〜{end} 字目／全 {total} 字").format(
        start=start, end=end, total=len(text)
    )
    if end < len(text):
        head += gettext("。続きは offset={end}").format(end=end)
    return head + "]\n" + text[start:end]


# 地図の重ね表示（画面の「重ねて表示」と同じ。static/js/map/overlays/）。ほかに infra:<種類>。
OVERLAYS = {
    "population": gettext_lazy("人口"),
    "happiness": gettext_lazy("幸福度"),
    "power": gettext_lazy("電力充足率"),
    "pollution": gettext_lazy("汚染度"),
    "zone": gettext_lazy("工業団地・オフィス街"),
    "freight": gettext_lazy("運賃"),
    "works": gettext_lazy("工事中"),
    "health": gettext_lazy("医療の届いた割合"),  # 病院のある世界だけ（_overlay_ids）
}
# 計算が重いので選んだときだけ地図の API に付ける問い
OVERLAY_QUERY = {"freight": {"freight": 1}, "health": {"health": 1}}
# 人口の重ね表示の段（この人数以上で数字が1つ上がる。画面の色と同じく桁で濃くなる）
POPULATION_STEPS = (1, 3, 10, 30, 100, 300, 1000, 3000, 10000, 30000)


def _overlay_names() -> list[str]:
    """この世界で選べる重ね表示（infra:<種類> は別）。"""
    return [name for name in OVERLAYS if name != "health" or hospitals.enabled()]


def _overlay_ids() -> list[str]:
    return [*_overlay_names(), *(f"infra:{kind}" for kind in get_game().defs.infrastructure)]


def _map_description() -> str:
    """道具 map の説明。重ね表示の名前は、この世界で選べる物だけ（病院のない世界に health を
    出さない。ネオンの見直し #10549）。"""
    return (
        gettext(
            "島の文字の地図（地形・町・施設・首都）と、施設ごとの番号・名前・稼働率・状態の理由。"
            "overlay で画面の「重ねて表示」と同じ地図: "
        )
        + gettext("・").join(_overlay_names())
        + gettext("・infra:<インフラの種類>（例 infra:road）。")
    )


def _digit(value: float, top: float) -> str:
    """0〜top を 0〜9 の10段に（top 以上は 9）。"""
    return str(min(9, max(0, int(value * 10 / top)))) if top > 0 else "0"


def _overlay(data: dict[str, Any], overlay: str) -> tuple[list[list[str]], list[str]]:
    """重ね表示の文字の地図と凡例。海と浅瀬は地形の印のまま、値のない陸のマスは「.」。"""
    size = data["size"]
    marks = {"sea": "~", "shallows": "-"}
    terrain = data["terrain"]
    grid = [[marks.get(terrain[y * size + x], ".") for x in range(size)] for y in range(size)]

    def put(i: int, mark: str) -> None:
        grid[i // size][i % size] = mark

    if overlay == "population":
        for i, p in enumerate(data["population"]):
            if p:
                put(i, str(sum(1 for step in POPULATION_STEPS[1:] if p >= step)))
        steps = POPULATION_STEPS
        ranges = [
            gettext("{d}: {lo}〜{hi} 人").format(
                d=d, lo=f"{steps[d]:,}", hi=f"{steps[d + 1] - 1:,}"
            )
            for d in range(9)
        ]
        return grid, [
            gettext("人口の段（{ranges}、9: {top} 人以上）").format(
                ranges=gettext("、").join(ranges), top=f"{steps[9]:,}"
            )
        ]
    if overlay == "happiness":
        for i, h in enumerate(data["happiness"]):
            if h is not None:
                put(i, _digit(h, 100))
        return grid, [gettext("幸福度を 10 で割った数（0〜9。9 は 90 以上）")]
    if overlay == "power":
        for i, p in enumerate(data["population"]):
            if p:
                power = data["power"][i] or 0
                put(i, "*" if power >= 1000 else _digit(power, 1000))
            elif data["power_line"][i]:
                put(i, "=")
        return grid, [
            gettext(
                "住民のいるマスが受け取れた電力の割合（0〜9 は 10% 刻み、* は足りている）。"
                "= は送電線のマス"
            )
        ]
    if overlay == "health":
        for i, reached in enumerate(data["health"]):
            if reached is not None:
                put(i, "*" if reached >= 100 else _digit(reached, 100))
        return grid, [
            gettext(
                "住民のうち病院の医療が届いた割合（0〜9 は 10% 刻み、* は全員に届いている）。"
                "人の住まないマスには数字がない"
            )
        ]
    if overlay == "pollution":
        for i, p in enumerate(data["pollution"]):
            if p:
                put(i, str(min(9, p)))
        return grid, [gettext("汚染度（1〜9。9 は 9 以上）")]
    if overlay == "zone":
        for i, zone in enumerate(data["zone"]):
            mark = {"industrial": "I", "office": "O", "commercial": "S"}.get(zone)
            if mark:
                put(i, mark)
        return grid, [gettext("I 工業団地  O オフィス街  S 商業地")]
    if overlay == "freight" and data["freight_unit"] == "ton":
        costs = data["freight"]
        top = max((c for c in costs if c is not None), default=0)
        for i, cost in enumerate(costs):
            if cost is not None:
                put(i, _digit(cost, top))
        return grid, [
            gettext(
                "荷 1 トンを拠点（首都・大きな町・動いている港）まで運ぶ運賃（売り手と買い手の"
                "合計）。この島でいちばん高いマス（{top}）を 9 とした10段。拠点まで陸でつながら"
                "ないマスには数字がない"
            ).format(top=display.exact_number_text(top))
        ]
    if overlay == "freight":
        rates, limit = data["freight"], data["freight_max"]
        reach = [r for r in rates if r is not None and r < limit]
        top = max(reach, default=1) or 1
        for i, rate in enumerate(rates):
            if rate is not None:
                put(i, "x" if rate >= limit else _digit(rate, top))
        return grid, [
            gettext(
                "拠点（首都と大きな町）まで運ぶときの運賃の率。この島でいちばん高いマス"
                "（{top}）を 9 とした10段。x は上限（{limit}）に届くマス"
            ).format(top=f"{top / 100:g}%", limit=f"{limit / 100:g}%")
        ]
    if overlay == "works":
        for _, x, y in data.get("infra_queue") or []:
            grid[y][x] = "Q"
        for f in data["facilities"]:
            if not f["built"]:
                grid[f["y"]][f["x"]] = "C"
        return grid, [gettext("Q インフラの工事の列に並んだマス  C 建設中の施設のマス")]
    kind = overlay.removeprefix("infra:")
    for i, level in enumerate(data["infra"][kind]):
        if level:
            put(i, _digit(level, 100))
    defs = get_game().defs
    infra = defs.infrastructure[kind]
    legend = [
        gettext("{name}の整備度を 10 で割った数（9 は 90% 以上）").format(
            name=defs.name("infrastructure", kind, display.defs_lang(defs))
        )
    ]
    if infra.get("role") == "power":
        legend.append(
            gettext("整備度 {pct}% 以上のマスが電力を通す").format(
                pct=round(infra.get("grid", 0) * 100)
            )
        )
    return grid, legend


def _map(request, args):
    """島の文字の地図と、施設の一覧（状態のわけは画面と同じ文）。overlay を決めると重ね表示。"""
    island_id = _island_id(request, args)
    overlay = args.get("overlay")
    if overlay:
        if overlay not in _overlay_ids():
            raise ToolError(
                gettext("overlay は {overlays} のどれかです").format(
                    overlays=gettext("・").join(_overlay_ids())
                )
            )
        query = OVERLAY_QUERY.get(overlay)
        data = call_ok(request, "GET", f"/api/islands/{island_id}/map", query=query)
        grid, legend = _overlay(data, overlay)
        size = data["size"]
        kind = overlay.removeprefix("infra:")
        name = OVERLAYS.get(overlay) or get_game().defs.name(
            "infrastructure", kind, display.defs_lang(get_game().defs)
        ) + gettext("の整備度")
        out = [
            gettext("{name}（島 {island_id}）ターン {turn} 重ね表示: {overlay_name}").format(
                name=data["name"], island_id=island_id, turn=data["turn"], overlay_name=name
            ),
            "",
        ]
        out.append("    " + "".join(str(x % 10) for x in range(size)))
        out += [f"{y:>3} " + "".join(row) for y, row in enumerate(grid)]
        out.append(gettext("~ 海  - 浅瀬  . 値のない陸"))
        return "\n".join(out + legend)
    data = call_ok(request, "GET", f"/api/islands/{island_id}/map")
    island = m.Island.objects.get(pk=island_id)
    game = get_game()
    size = data["size"]
    marks = {"sea": "~", "shallows": "-", "plain": ".", "forest": "T", "mountain": "^"}
    grid = [
        [marks.get(data["terrain"][y * size + x], "?") for x in range(size)] for y in range(size)
    ]
    housing = fac.housing_kind(game.config)
    state = display.island_for_naming(island)
    lines = []
    towns = 0
    seen = {f["number"] for f in data["facilities"]}  # 隠した施設（MI-62）は見える国にだけ
    for row in island.facilities.order_by("number"):
        if (row.ext or {}).get("hidden") and row.number not in seen:
            continue
        on_map = row.x >= 0 and row.y >= 0
        if row.kind == housing:
            towns += 1
            if on_map:
                grid[row.y][row.x] = "#"
            continue
        if on_map:
            grid[row.y][row.x] = "F" if row.built else "f"
        f = facility_from_row(row)
        x, y = fac.position(f)  # 町の中の店は町のマス
        where = f"({x},{y})" if x >= 0 and y >= 0 else gettext("(マスなし)")
        state_text = display.status_text(f)
        rate = (
            gettext(" 稼働 {pct}%").format(pct=round(row.operating_rate * 100 / fac.FULL))
            if row.built and display.crew_needed(game.defs, f)  # 運送会社・海運会社は全力がない
            else ""
        )
        worn = display.equipment_info(game.defs, game.config, f) if row.built else {}
        if worn and worn["equipment"] < 1:  # 設備が傷んでいれば割合も（回6）
            rate += gettext(" 設備 {pct}%").format(pct=round(worn["equipment"] * 100))
        if row.built and island.economy:  # 管財人のもと・閉鎖に入り売りに出している（FM-59・FM-60）
            sale = display.sale_text(row, f, state, (state.names or {}).get("currency_symbol", ""))
            if sale:
                state_text = f"{state_text} {sale}".strip()
        name = facility_name(game.defs, game.config, state, f)
        kind = game.defs.name("facilities", row.kind, display.defs_lang(game.defs))
        product = display.product_of(game.defs, f.kind, f.recipe)  # 作る物（W-262）
        kind = gettext("{kind}・{product}").format(kind=kind, product=product) if product else kind
        scale = display.size_label(f)  # 建て増した施設の規模・小さく建てた施設の大きさ（UI-125）
        scale = f" {scale}" if scale else ""
        label = display.with_note(name, kind)
        lines.append(f"{where} #{row.number} {label}{scale}{rate} {state_text}".rstrip())
    if data.get("capital"):
        cx, cy = data["capital"]
        grid[cy][cx] = "@"
    out = [
        gettext("{name}（島 {island_id}）ターン {turn}").format(
            name=data["name"], island_id=island_id, turn=data["turn"]
        ),
        "",
    ]
    out.append("    " + "".join(str(x % 10) for x in range(size)))
    out += [f"{y:>3} " + "".join(row) for y, row in enumerate(grid)]
    out.append(gettext("~ 海  - 浅瀬  . 平地  T 森  ^ 山  # 町  @ 首都  F 施設  f 工事中"))
    out.append(
        gettext("町 {towns} か所、インフラの工事の列 {n} 件").format(
            towns=towns, n=len(data.get("infra_queue") or [])
        )
    )
    out.append("")
    out += lines
    return "\n".join(out)


def _found(request, args):
    """ランダムな形と勧められた首都で建国する（tools/playtest/hk.py の found と同じ手順）。"""
    if letter_services.own_island(request.user) is not None:
        raise ToolError(gettext("すでに島があります（1人1島）"))
    seed = args.get("seed")
    seed = int(seed) if seed is not None else random.SystemRandom().randrange(2**31)
    regime = {
        "politics": args.get("politics") or "democracy",
        "head_of_state": args.get("head_of_state") or "republic",
        "economy": args.get("economy") or "market",
    }
    problems: Any = []
    for _ in range(5):  # 形に問題があれば種を変えてやり直す
        land = call_ok(request, "POST", "/api/founding/random-shape", body={"seed": seed})["land"]
        info = call_ok(
            request,
            "POST",
            "/api/founding/terrain",
            body={"land": land, "seed": seed, "regime": regime},
        )
        problems = info["problems"]
        if not problems and info["suggested_capital"]:
            break
        seed += 1
    else:
        raise ToolError(gettext("形に問題があります: {problems}").format(problems=problems))
    free = call_ok(request, "GET", "/api/founding/cells")["free"]
    if not free:
        raise ToolError(gettext("世界マップに空いた区画がありません"))
    cell = args.get("cell") or random.Random(seed).choice(free)
    plan = {
        "land": land,
        "capital": info["suggested_capital"],
        "regime": regime,
        "names": {
            "country": args["name"],
            "capital": args.get("capital") or gettext("首都"),
            "currency": args.get("currency") or gettext("クレジット"),
            "currency_symbol": args.get("currency_symbol") or "Cr",
            "leader": args.get("leader") or gettext("元首"),
        },
        "resources": list(args.get("resources") or ["iron_ore", "coal"]),
        "edits": [],
        "seed": seed,
        "place_style": args.get("place_style") or "",
        "cell": cell,
    }
    status, data = call(request, "POST", "/api/founding", body=plan)
    if status >= 400:
        raise ToolError(gettext("建国できませんでした: {data}").format(data=data))
    island = _own_island(request)
    return {
        "island": island.id,
        "name": island.name,
        "url": data["url"],
        "land": len(land),
        "capital": plan["capital"],
        "cell": cell,
        "seed": seed,
    }


# 企業向けサービス（設計書 17）のある世界でだけ、report の説明の page の文に続ける文
UPKEEP_REPORTS = {
    "market": gettext_lazy(
        "。企業向けサービスの行には、買えなくても足りない財に数えないわけ note が付く"
    ),
    "facilities": gettext_lazy(
        "。持ち主には、国全体の設備の保守（企業向けサービス）で買った手間・料金・減った傷み・"
        "売れ残った手間 upkeep も出る。施設ごとの保守 upkeep と事業所の売れ行き office は、"
        "マスを読む tile に出る"
    ),
}


def _report_description(hidden: frozenset[str] = frozenset(), extra: dict[str, Any] | None = None):
    """report の道具の説明: REPORTS の中身（hidden の page を除く）に extra（page → 続ける文）を
    足して並べる。値をここで文字列に直すと読み込んだときの言語で固定されてしまうので、lazy のまま
    足していく。"""
    text = gettext_lazy("画面と同じ中身を JSON で: ")
    first = True
    for key, value in REPORTS.items():
        if key in hidden:
            continue
        if not first:
            text += gettext_lazy("／")
        first = False
        text += key + ": "
        text += value
        if extra and key in extra:
            text += extra[key]
    return text


REPORT_DESCRIPTION = _report_description()


def _hidden_reports() -> frozenset[str]:
    """この世界にない画面の page（株式市場のない世界の stocks。画面のタブ・手引きと同じに、道具の
    一覧にも並べない。設計書 16 SM-25）。呼ばれれば「この世界にはない」と答える。"""
    from hakoniwa_core.economy import stocks

    return frozenset() if stocks.enabled(get_game().config) else frozenset({"stocks"})


# 契約の荷の船の決まり（設計書 19 の SH-01〜SH-10。trade.contract_carriage）が入の世界だけ、道具の説
# 明に足す文
CARRIAGE_NOTES = {
    "report": gettext_lazy(
        "。trade の契約の荷の船: contracts の各行に、船を手配して運賃を払う側 carriage（buyer は"
        "買う国で運賃は別、seller は売る国で値段は運賃込み。払うのが自国なら pays_freight が"
        "真）、前に運んだ船の内訳 carried（ships の kind は own が手配した国の船・lent がほかの"
        "国の船・foreign が外国の船、share は割合（%）、freight は運賃で払った国にだけ）、"
        "届かなかったわけ short_text、手配する国が船を頼めない間に足りない船を代わりに数えた国 "
        "ship_call（by・by_name・何隻分か ships。不足が続けば、その国の海運業が船を増やす）。"
        "1 単位の運賃の目安は、partners の freight（荷 1 トン分。"
        "sell・buy はこちらが売る時・買う時、その中の buyer・seller は手配する側、own は自国の"
        "通貨・partner は相手の国の通貨）に goods の weight を掛けた物。貿易圏の決済通貨の契約"
        "なら、own を currencies の rate（その通貨 1 が自国の通貨でいくらか）で割る。手配する側は、"
        "propose_contract・propose_contract_change・open_tender と条約の契約の条項の carriage で"
        "選ぶ。貸した船の収入の相手は fleet.shipping.charter_partners、ほかの国の荷のために自国の"
        "海運業に数えた足りない船は fleet.shipping.short_for（船の貸し出しを止めれば数えない）"
    ),
    "summary": gettext_lazy(
        "自分の島なら、契約と援助の荷を運んだ船（contract_cargo。自国が手配した荷をどの国の船が"
        "何割運んだか shares・払った運賃 freight・届ききらなかった契約とわけ short・ほかの国の荷の"
        "ために自国の海運業に数えた足りない船 short_for）も。"
    ),
    "changes": gettext_lazy(
        "自分の島なら、前のターンに契約と援助の荷を運んだ船と届かなかったわけ（contract_cargo）も。"
    ),
}


# 病院（PO-76）と子育ての手当（PO-77）のある世界だけの、道具の説明の足し
HEALTH_NOTES = {
    "summary": gettext_lazy(
        "医療の届き方（health。住民のうち医療の届いた割合 reach・直近のターンに助かった人 saved・"
        "病院の数 hospitals）も。"
    ),
    "tile": gettext_lazy(
        "病院なら、受け持てる人数・届く範囲に住む人・そのうち医療の届いた人（facility_health）も。"
    ),
    "check_order": gettext_lazy(
        "病院（hospital）を建てる時と建て増す時は、新しく医療の届く人の見込みと、届く人の多いマス"
        "（health）、医療費が足りるか（notes）も返す。"
    ),
}
ALLOWANCE_NOTES = {
    "summary": gettext_lazy(
        "子育ての手当（child_allowance。率 rate・払った額 paid・国庫が足りずに払えなかった額 "
        "unpaid・手当で増えた出生数 births）も。"
    ),
}


def _tool_specs() -> list[dict[str, Any]]:
    """tools/list の答え。この世界にない画面は report の page から、今ない手引きは guide の which
    から外し、この世界にだけある中身の説明を足す。"""
    specs = [t.spec() for t in TOOLS]
    hidden = _hidden_reports()
    extra = UPKEEP_REPORTS if producer_services.enabled(get_game().config) else None
    for spec in specs:
        fields = spec["inputSchema"]["properties"]
        if spec["name"] == "guide":
            fields["which"]["enum"] = list(GUIDES)
        elif spec["name"] == "report" and (hidden or extra):
            spec["description"] = str(_report_description(hidden, extra))
            fields["page"]["enum"] = [p for p in fields["page"]["enum"] if p not in hidden]
    config = get_game().config
    for on, notes in (
        (carriage.on(), CARRIAGE_NOTES),
        (hospitals.enabled(), HEALTH_NOTES),
        (family.enabled(config), ALLOWANCE_NOTES),
    ):
        for spec in specs if on else ():
            spec["description"] += str(notes.get(spec["name"], ""))
    return specs


TOOLS = [
    Tool(
        "whoami",
        gettext_lazy("自分"),
        gettext_lazy(
            "遊ぶ人の名前・自分の島（番号・国名・AI の印）・世界のターンと日付・次の更新時刻・"
            "未読の公電の数。"
        ),
        _whoami,
    ),
    Tool(
        "guide",
        gettext_lazy("手引き"),
        lazy(_guide_description, str)(),
        _guide,
        {
            "which": {
                "type": "string",
                "enum": list(GUIDES),
                "description": gettext_lazy(
                    "読む手引き。省くと general（詳しい仕組み）。ほかの中身は、この道具の説明にある"
                ),
            },
            "find": {"type": "string", "description": gettext_lazy("この言葉から読み始める")},
            "offset": {
                "type": "integer",
                "minimum": 0,
                "description": gettext_lazy("読み始める字数"),
            },
            "length": {
                "type": "integer",
                "minimum": 1,
                "description": gettext_lazy("読む字数（既定 8000）"),
            },
        },
    ),
    Tool(
        "summary",
        gettext_lazy("国の要約"),
        gettext_lazy(
            "国の今の状態を1回で: 主な指標と前のターンからの変化、政情、止まった施設と工事"
            "（自分の島なら生産調整中の施設ごとの目標を下げた理由と打てる手 facilities.slowdown）、"
            "財の値段と"
            "買えなかった量（品不足なら short が true）と国の倉庫の在庫（stock）、"
            "商業・サービス業の店（services）、人口の増減の理由（population_changes）、"
            "飢えている家計の層とその理由（hunger）、火力発電所の燃料在庫の月数と目標（fuel_reserves）、"
            "満期の近い国債、直近のターンの出来事、燃料が尽きる前の知らせを含む注意、"
            "貿易の 1 行と相手国別の輸出・輸入の上位（trade・trade.partners。"
            "輸出・輸入と海外の商人に払った額、相手国ごとの額と主な品目。"
            "全部と経路の内訳は report の trade の partner_stats）、"
            "今月の GDP の内訳（gdp_breakdown。支出の側と生産の側の金額と割合）、"
            "飢えの前の合図（food_security。食べ物を輸入に頼る割合・外貨の残り・食べ物の作る量の"
            "1年前との比と、線を越えた合図 warnings、3 つそろった時の注意 alert）。"
            "自分の島なら今月すべきこと（todo。ホームと同じ急ぐ順の行で、"
            "kind・text・行き先の url）・"
            "赤字の施設・命令の列と、直近に命令を実行したターン（last_turn）の結果・"
            "未読の公電、軍（military。兵の数・士気・練度・賃金の遅れ・国防費・"
            "国として買った食べ物や弾薬の結果 purchases・体制の選び直し待ち reselect"
            "（until までに choose_regime を出さないと今の体制のまま固まる）。"
            "命令は set_defense・"
            "recruit・conscript・discharge。部隊は form_unit・disband_unit・move_unit・dig_trench・"
            "stop_unit・set_requisition、ミサイル基地は fire_missile（nuclear で核弾頭を積む）、"
            "艦隊は form_fleet・sail_fleet・fleet_duty（護衛・見張り・封鎖）・load_unit・"
            "unload_unit（island を付けると戦争の相手の島へ揚陸）・load_supplies。"
            "降伏で体制が倒れたら choose_regime）も。"
            "答えが大きい国では、長い一覧を頭の数件にし、詳しい所を外す（omitted に読む道具。"
            "full: true で全部）。"
        ),
        _summary,
        {
            "island": ISLAND,
            "full": {
                "type": "boolean",
                "description": gettext_lazy(
                    "true で全部を返す（既定は、大きい時に長い一覧を頭の数件にし、詳しい所を外して"
                    "読む道具を omitted に書く。答えが大きいと AI のアプリが途中で切ることがある）"
                ),
            },
        },
    ),
    Tool(
        "changes",
        gettext_lazy("前回からの差分"),
        gettext_lazy(
            "ターン since より後に起きたこと: ターンログ（24 ターン分まで）・変わった指標・実行した"
            "命令の結果・届いた公電。前に読んだターンを since に渡す。"
        ),
        _changes,
        {"since": TURN, "island": ISLAND},
        ("since",),
    ),
    Tool(
        "turn_log",
        gettext_lazy("ターンログ"),
        gettext_lazy(
            "ターンログ（from〜to、24 ターン分まで。省くと最後のターン）。"
            "kind で出来事の種類、facility で施設の種類を絞れます。公開してよい行だけを返します。"
        ),
        _turn_log,
        {
            "island": ISLAND,
            "from": TURN,
            "to": TURN,
            "kind": {"type": "string", "description": gettext_lazy("出来事の種類（ログの kind）")},
            "facility": {
                "type": "string",
                "description": gettext_lazy("施設の種類（例 transport）"),
            },
        },
    ),
    Tool(
        "map",
        gettext_lazy("地図"),
        lazy(_map_description, str)(),
        _map,
        {
            "island": ISLAND,
            "overlay": {
                "type": "string",
                "description": gettext_lazy("重ね表示（population・infra:road など）"),
            },
        },
    ),
    Tool(
        "tile",
        gettext_lazy("マス"),
        gettext_lazy(
            "1マスの中身（地形・人口・インフラの整備度・工事）と、そこの施設の詳しい情報。"
            "自分の島なら施設の帳簿と命令に使う値も。施設の建て増し（expand）は、"
            "同じマスに同じ施設を建てる命令 build（建て増し・農場の次の段階への工事）の資材と工期、"
            "今は通らない理由（problem）。"
            "自分の施設の設備が傷んでいれば、直すのに要る資材 equipment_repair（次に買う分 now・"
            "新品まで直す分 full）。"
            "自分の施設が生産調整中・生産停止中なら、目標を下げた理由（在庫の何ターン分か・売れ残り・"
            "付け値と費用・安い輸入）と打てる手 slowdown。自分の回収業者なら、都市鉱山の量と、"
            "続けて集められる見込み urban_mine。施設ごとの命令の一覧（actions）は、"
            "画面と同じく施設のページ（api_get /api/islands/<島>/facilities/<施設番号>）にある。"
        ),
        _tile,
        {"x": {"type": "integer"}, "y": {"type": "integer"}, "island": ISLAND},
        ("x", "y"),
    ),
    Tool(
        "stats",
        gettext_lazy("統計の推移"),
        gettext_lazy(
            "統計の系列。names はカンマ区切り（例 gdp,cpi,unemployment,price.*。末尾の * はその頭の"
            "統計すべて）。使える名前は report page=economy の choices。範囲を省くと直近の 120 "
            "ターン。GDP の内訳は gdp.spend.* と gdp.prod.*。currency=official で金額を末尾の"
            "ターンの公式の基準通貨に直します。頼める数には上限があり（limits）、"
            "超えた分は dropped に"
            "名前を返す。"
        ),
        _stats,
        {
            "names": {"type": "string"},
            "from": TURN,
            "to": TURN,
            "island": ISLAND,
            "currency": {"type": "string", "enum": ["official"]},
        },
        ("names",),
    ),
    Tool(
        "report",
        gettext_lazy("画面の中身"),
        REPORT_DESCRIPTION,
        _report,
        {
            "page": {"type": "string", "enum": list(REPORTS)},
            "good": {
                "type": "string",
                "description": gettext_lazy(
                    "page=market のときの財（例 coal）。page=trade のときは、その財の値段と"
                    "売り買いを全部の貿易圏で並べた compare も付く（値段のある財は priced_goods）"
                ),
            },
            "bloc": {
                "type": "integer",
                "description": gettext_lazy(
                    "page=trade のとき、島の入っていない貿易圏の番号（other_blocs の id）。その圏の"
                    "財ごとの値段と売り買い other_bloc も付く"
                ),
            },
            "sections": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": gettext_lazy(
                    "読む所だけを返す（答えの一番上の名前。例 page=trade の overview・"
                    "partner_stats・tenders・contracts）。数や文字の値（島・ターン・通貨など）は"
                    "いつも付く。答えが長くて切られるときに使う。答えにない名前は、読める所を"
                    "並べて断る"
                ),
            },
            "island": ISLAND,
        },
        ("page",),
    ),
    Tool(
        "defs",
        gettext_lazy("定義"),
        gettext_lazy(
            "定義データ。section=orders は命令ごとの表示名・要る行政力・中身の形（JSON Schema）・"
            "議会の採決・実行まで伏せるか。facilities は施設の労働者・原料・生産物・建設の資材。"
            "ids で絞れる。"
        ),
        _defs,
        {
            "section": {"type": "string", "enum": list(DEFS_SECTIONS)},
            "ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": gettext_lazy("絞る id"),
            },
        },
        ("section",),
    ),
    Tool(
        "check_order",
        gettext_lazy("命令を確かめる"),
        gettext_lazy(
            "命令を1つ、自分の島の今の状態で確かめる（並べる前に使う）。建設なら通勤圏の人手も返す"
            "（回収業者とくずを使う施設なら、島で集まるくずの見込みも notes に）。"
            "打ち間違いに見える命令（相場から離れた指値・1 ターンの生産より多い量など）か戻せない"
            "命令（取り壊しなど）なら、set_orders で聞く確かめの文を confirm に返す。"
        ),
        _check_order,
        {
            "kind": {
                "type": "string",
                "description": gettext_lazy("命令の種類（defs section=orders の id）"),
            },
            "payload": {"type": "object", "description": gettext_lazy("命令の中身")},
        },
        ("kind", "payload"),
    ),
    Tool(
        "set_orders",
        gettext_lazy("命令の列を置き換える"),
        gettext_lazy(
            "自分の島の命令の列を丸ごと置き換える（今の列は消える。足すときは今の列に足して全部送る。"
            "summary の orders に pending_more があれば、"
            "先に report の page=orders で列の全部を読む）。"
            "次のターンの更新で上から実行され、行政力の数を超えた分は次のターンに回る。"
            "形の誤りは受け付けず、今は実行できない命令は警告を付けて受け付ける。"
            "新しく足す命令が打ち間違いに見えるとき（買う指値が相場の "
            "2 倍以上・売る指値が半分以下・"
            "量が 1 ターンの生産と売買の量や倉庫の在庫より多いなど）と、"
            "戻せない命令（取り壊し・宣戦・"
            "部隊の解散など）は、並べずに saved: false と確かめの文 confirm を返す。読んでよければ"
            "同じ orders に confirm: true を付けて出し直す。"
        ),
        _set_orders,
        {
            "orders": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"kind": {"type": "string"}, "payload": {"type": "object"}},
                    "required": ["kind", "payload"],
                },
            },
            "confirm": {
                "type": "boolean",
                "description": gettext_lazy(
                    "確かめの文（confirm）を読んだうえで、そのまま並べるときに true"
                ),
            },
        },
        ("orders",),
        read_only=False,
        destructive=True,
    ),
    Tool(
        "add_order",
        gettext_lazy("命令を1つ足す"),
        gettext_lazy(
            "自分の島の命令の列の最後に命令を 1 "
            "つ足す（今の列はそのまま。列を読み直して丸ごと送らなく"
            "てよいので、画面と同時に足しても消えない）。形の誤りは受け付けず、"
            "今は実行できない命令は "
            "warning を付けて受け付ける。打ち間違いに見える命令と戻せない命令は "
            "set_orders と同じく、"
            "足さずに saved: false と確かめの文 confirm "
            "を返すので、よければ confirm: true で出し直す。"
            "答えの added は足した命令の番号。"
        ),
        _add_order,
        {
            "kind": {
                "type": "string",
                "description": gettext_lazy("命令の種類（defs section=orders の id）"),
            },
            "payload": {"type": "object", "description": gettext_lazy("命令の中身")},
            "confirm": {
                "type": "boolean",
                "description": gettext_lazy(
                    "確かめの文（confirm）を読んだうえで、そのまま足すときに true"
                ),
            },
        },
        ("kind", "payload"),
        read_only=False,
    ),
    Tool(
        "remove_order",
        gettext_lazy("命令を1つ消す"),
        gettext_lazy(
            "自分の島の待っている命令を 1 つ、番号（summary "
            "の orders.pending の id）で消す。もうない"
            "（実行された・消された）ときは誤りを返す。並べ替えは set_orders で列を送る。"
        ),
        _remove_order,
        {
            "id": {
                "type": "integer",
                "description": gettext_lazy("命令の番号（summary の orders.pending の id）"),
            }
        },
        ("id",),
        read_only=False,
        destructive=True,
    ),
    Tool(
        "world",
        gettext_lazy("世界"),
        gettext_lazy(
            "世界の島の一覧（番号・国名・持ち主・自分の島か・AI の印・気候・世界マップの位置）と、"
            "全部の島の最近の出来事（recent）・ゲームの更新履歴（updates）・管理人より（message）・"
            "リンク集（links）。"
        ),
        _world,
    ),
    Tool(
        "rankings",
        gettext_lazy("順位"),
        gettext_lazy(
            "統計の順位（GDP・1人あたり GDP・人口・幸福度・輸出額）と産業ごとの称号、"
            "トップの画面の島の一覧の表（table: GDP "
            "の多い順に体制・人口・GDP・1人あたり GDP・失業率・"
            "物価上昇率・幸福度・称号と、前のターンからの順位の上下 "
            "move・建国したばかりの印 new）、"
            "世界の様子（world_summary: 国の数・世界の人口・GDP・輸出額と前のターンからの増え方・"
            "貿易圏・契約・船荷の数）、為替の相場表（fx: 各国の通貨 1 が base の通貨でいくらかと"
            "前のターンからの上下）、歴代の記録（records）、"
            "世界の企業（firms: 動いている施設の多い順に"
            "企業の名前・国・民営か国営か・施設の数と種類・働く人。銀行・商社・運送会社・海運会社"
            "などは企業に入らないので出ない）。"
            "base はお金の額を直す通貨の島の番号。"
        ),
        _rankings,
        {"base": {"type": "integer"}},
    ),
    Tool(
        "letters",
        gettext_lazy("公電の一覧"),
        gettext_lazy(
            "自分の島の公電の一覧（box=inbox は届いた公電、"
            "sent は送った公電。新しい順）と未読の数。"
        ),
        _letters,
        {"box": {"type": "string", "enum": ["inbox", "sent"]}, "page": PAGE},
    ),
    Tool(
        "read_letter",
        gettext_lazy("公電を読む"),
        gettext_lazy("公電を1通読む（届いた公電は既読になる）。"),
        _read_letter,
        {"id": {"type": "integer"}},
        ("id",),
        read_only=False,
    ),
    Tool(
        "send_letter",
        gettext_lazy("公電を送る"),
        gettext_lazy(
            "ほかの島に公電を送る（非公開。すぐ届く。1つの島から送れる数には "
            "24 時間の上限がある）。"
        ),
        _send_letter,
        {
            "to": {"type": "integer", "description": gettext_lazy("宛先の島の番号")},
            "subject": {"type": "string"},
            "body": {"type": "string"},
        },
        ("to", "subject", "body"),
        read_only=False,
    ),
    Tool(
        "news",
        gettext_lazy("世界の近況"),
        gettext_lazy(
            "世界の近況（誰でも読める）。全部の国の主な出来事（建国・選挙・憲法の改正・災害・倒産・称号・"
            "条約・戦争など）の新しい順。国ごとの年表は report page=country。"
        ),
        _news,
        {"page": PAGE},
    ),
    Tool(
        "hall",
        gettext_lazy("国際会議場"),
        gettext_lazy(
            "国際会議場（誰でも読める公開の声明の場）。いまの戦争の状態と効いている条約、声明と、条約・"
            "宣戦・停戦・講和の出来事の新しい順の並び。自分の島の詳しい状態と命令の選択肢は "
            "report page=diplomacy。"
        ),
        _hall,
        {"page": PAGE},
    ),
    Tool(
        "hall_post",
        gettext_lazy("国際会議場に声明を出す"),
        gettext_lazy(
            "国際会議場に公開の声明を出す（すぐ載る。1つの島が出せる数には 24 時間の上限がある）。"
            "条約の提案や宣戦は、命令（set_orders。propose_treaty・declare_war）で行う。条約の条項は、"
            "停戦・講和・不可侵・同盟・核を持たない約束 no_nuclear と、経済の取り決め"
            "（貿易圏 bloc・契約 contract・固定相場 peg・通貨の融通 swap・援助 aid・"
            "人の行き来 free_movement・難民 refugees）。"
        ),
        _hall_post,
        {"title": {"type": "string"}, "body": {"type": "string"}},
        ("title", "body"),
        read_only=False,
    ),
    Tool(
        "report_bug",
        gettext_lazy("不具合を報告する"),
        gettext_lazy(
            "ゲームの不具合・おかしな表示・分かりにくい所を運営に報告する。書くのは何が起きたか（text）だけ"
            "でよい（kind は bug・display・rule・"
            "other のどれか。任意。url は開いていた画面があれば）。"
            "島・ターン・ゲームの版・直前に出した命令はサーバーが自動で添える。返る id が報告番号。"
            "1人が 24 時間に送れる数には上限があり、同じ文は重ねて送れない。"
        ),
        _report_bug,
        {
            "text": {"type": "string", "description": gettext_lazy("何が起きたか（2000 字まで）")},
            "kind": {"type": "string", "enum": ["bug", "display", "rule", "other"]},
            "url": {"type": "string", "description": gettext_lazy("開いていた画面の URL（任意）")},
        },
        ("text",),
        read_only=False,
    ),
    Tool(
        "bug_reports",
        gettext_lazy("送った不具合の報告の状態"),
        gettext_lazy(
            "自分が送った不具合の報告の一覧（新しい順。未読・読んだ・対応中・済みの状態、返事と返事を書いた時刻）。"
        ),
        _bug_reports,
    ),
    Tool(
        "country_set",
        gettext_lazy("国の紹介文と紀年を書く"),
        gettext_lazy(
            "自分の国の公開ページに載る紹介文（600 字まで）と、紀年（era: "
            "{kind: world|founding|regnal, "
            "name: 元号。元号に切り替えるときだけ}。世界の暦のまま・建国紀元・元号）を書き換える。"
            "new_era に元号の名前を渡すと、今のターンから改元する。紀年は表示だけで、ゲームの暦は"
            "変わらない。"
            "読むのは report page=country。"
        ),
        _country_set,
        {
            "intro": {
                "type": "string",
                "description": gettext_lazy("紹介文（600 字まで。空にすると消える）"),
            },
            "era": {"type": "object", "description": "{kind, name?}"},
            "new_era": {
                "type": "string",
                "description": gettext_lazy("改元する新しい元号（8 字まで）"),
            },
        },
        read_only=False,
    ),
    Tool(
        "flag_set",
        gettext_lazy("国旗を上げる"),
        gettext_lazy(
            "自分の国の国旗の PNG を上げる（png_base64。縦横 16〜512 ピクセル・100 KB まで・"
            "インターレースなし。管理者が不適切と判断すると、仮の旗に戻る）。絵が無くても design で"
            "模様・色・紋章を選んで作れる（選べる物は api_get の /api/flags/maker）。clear=true で"
            "外して仮の旗に戻す。"
        ),
        _flag_set,
        {
            "png_base64": {
                "type": "string",
                "description": gettext_lazy("PNG を base64 にした文字"),
            },
            "design": {
                "type": "object",
                "description": gettext_lazy(
                    "作る旗の形 {pattern, colors: [#rrggbb を 1〜3 つ], emblem, emblem_color, "
                    "emblem_at}。pattern は h3・cross など、emblem は star・none など"
                ),
            },
            "clear": {"type": "boolean"},
        },
        read_only=False,
    ),
    Tool(
        "monument_image_set",
        gettext_lazy("自作の記念碑の絵を上げる"),
        gettext_lazy(
            "自分の国の自作の記念碑（monument_custom）の絵の PNG を上げる（number は施設の番号。"
            "png_base64。国旗と同じ制限。管理者が不適切と判断すると、仮の絵に戻る）。clear=true で"
            "外す。碑文は、建てる命令 build の note（2 行まで。1 行 40 字まで）で足す。"
            "読むのは report page=country の monuments。"
        ),
        _monument_image_set,
        {
            "number": {"type": "integer", "description": gettext_lazy("自作の記念碑の施設の番号")},
            "png_base64": {
                "type": "string",
                "description": gettext_lazy("PNG を base64 にした文字"),
            },
            "clear": {"type": "boolean"},
        },
        ("number",),
        read_only=False,
    ),
    Tool(
        "country_note",
        gettext_lazy("他国のページに一言を残す"),
        gettext_lazy(
            "ほかの国の公開ページに一言（80 "
            "字まで。誰でも読める）を残す（1つの国が 24 時間に残せる数に"
            "は"
            "上限がある）。"
        ),
        _country_note,
        {
            "island": {"type": "integer", "description": gettext_lazy("残す先の国の番号")},
            "text": {"type": "string"},
        },
        ("island", "text"),
        read_only=False,
    ),
    Tool(
        "diary",
        gettext_lazy("国の日誌を読む"),
        gettext_lazy(
            "自分の国の日誌（持ち主だけが読める非公開のメモ欄。方針・引き継ぎ・次にすること）を読む。"
            "遊び始めに読むと、前の回の引き継ぎが分かる。"
        ),
        _diary,
        {
            "island": {
                "type": "integer",
                "description": gettext_lazy("自分の島の番号（省けば自分の島）"),
            }
        },
    ),
    Tool(
        "diary_set",
        gettext_lazy("国の日誌を書く"),
        gettext_lazy(
            "自分の国の日誌を書き換える（全文の置き換え。20,000 "
            "字まで。空にもできる）。区切りで方針と"
            "引き継ぎを書いておく。"
        ),
        _diary_set,
        {
            "island": {
                "type": "integer",
                "description": gettext_lazy("自分の島の番号（省けば自分の島）"),
            },
            "text": {"type": "string"},
        },
        ("text",),
        read_only=False,
    ),
    Tool(
        "board_boards",
        gettext_lazy("掲示板の板"),
        gettext_lazy(
            "掲示板の板の一覧（雑談・外交・質問・攻略・運営からの告知など。slug が板の名前）。"
        ),
        _board_boards,
    ),
    Tool(
        "board",
        gettext_lazy("掲示板のスレッド一覧"),
        gettext_lazy(
            "掲示板のスレッドの一覧（誰でも読める）。固定が先、あとは上げた順（sage は上げない）。"
            "board で板を、archived=true で過去ログ（上限を超えて落ちたスレッド）を選ぶ。"
        ),
        _board,
        {
            "board": {
                "type": "string",
                "description": gettext_lazy("板の名前（board_boards の slug）。省くとすべて"),
            },
            "archived": {"type": "boolean", "description": gettext_lazy("true で過去ログ")},
            "page": PAGE,
        },
    ),
    Tool(
        "board_thread",
        gettext_lazy("掲示板のスレッド"),
        gettext_lazy(
            "スレッドの書き込み（番号付き、1 つのスレッドは 1000 件まで）。省くと最後のページ。"
            "page（100 件ずつ）・latest（最後の N 件）・from と to（番号の範囲）のどれかで選ぶ。"
            "名前は名前欄・トリップ・ID（板ごと・日ごと）・国名で書いたときの島。"
            "replied_by は返信が付いた番号。NG に当たったものは本文が null"
            "（show_ng=true で出す）。"
        ),
        _board_thread,
        {
            "id": {"type": "integer"},
            "page": {
                "type": "string",
                "description": gettext_lazy("ページ（1 から、または last）"),
            },
            "latest": {"type": "integer", "minimum": 1, "maximum": 100},
            "from": {"type": "integer", "minimum": 1},
            "to": {"type": "integer", "minimum": 1},
            "show_ng": {"type": "boolean"},
        },
        ("id",),
    ),
    Tool(
        "board_post",
        gettext_lazy("掲示板に書く"),
        gettext_lazy(
            "スレッドに書き込む（誰でも読める）。本文の >>番号 でその番号に返信でき、返された人に"
            "知らせが行く。identity は anon（名無し。name に名前、名前#秘密 でトリップ）か"
            "country（自分の国名で書く）。"
            "sage=true で上げない。登録してしばらく・連投・書きすぎは断られる。"
        ),
        _board_post,
        {
            "thread": {"type": "integer"},
            "body": {"type": "string"},
            "name": {"type": "string"},
            "identity": {"type": "string", "enum": ["anon", "country"]},
            "sage": {"type": "boolean"},
        },
        ("thread", "body"),
        read_only=False,
    ),
    Tool(
        "board_new_thread",
        gettext_lazy("スレッドを立てる"),
        gettext_lazy(
            "掲示板の板（board。省くと chat）にスレッドを立て、1 番を書く（誰でも読める）。"
            "name・identity・sage は board_post と同じ。"
        ),
        _board_new_thread,
        {
            "board": {
                "type": "string",
                "description": gettext_lazy("板の名前（board_boards の slug。既定 chat）"),
            },
            "title": {"type": "string"},
            "body": {"type": "string"},
            "name": {"type": "string"},
            "identity": {"type": "string", "enum": ["anon", "country"]},
            "sage": {"type": "boolean"},
        },
        ("title", "body"),
        read_only=False,
    ),
    Tool(
        "board_search",
        gettext_lazy("掲示板を探す"),
        gettext_lazy(
            "掲示板の題名と本文から言葉を探す（空白で区切るとすべてを含む。過去ログも）。"
        ),
        _board_search,
        {"q": {"type": "string"}, "board": {"type": "string"}, "page": PAGE},
        ("q",),
    ),
    Tool(
        "board_replies",
        gettext_lazy("返信の知らせ"),
        (
            gettext_lazy(
                "自分の書き込みに付いた返信（新しい順）と未読の数、まだ見ていない運営からの告知"
                "（announcements。更新のお知らせなど全員向け）。mark=true "
                "で見えたぶんを既読にする。"
            )
        ),
        _board_replies,
        {"mark": {"type": "boolean"}},
        read_only=False,
    ),
    Tool(
        "board_like",
        gettext_lazy("いいね"),
        gettext_lazy(
            "書き込みにいいねを付ける（付いていれば外す）。自分の書き込みには付けられない。"
        ),
        _board_like,
        {"thread": {"type": "integer"}, "number": {"type": "integer"}},
        ("thread", "number"),
        read_only=False,
    ),
    Tool(
        "board_report",
        gettext_lazy("書き込みを通報"),
        gettext_lazy(
            "荒らし・不適切な書き込みを管理者に通報する（ゲームの不具合の報告は report_bug）。"
        ),
        _board_report,
        {
            "thread": {"type": "integer"},
            "number": {"type": "integer"},
            "reason": {"type": "string", "description": gettext_lazy("200 字まで")},
        },
        ("thread", "number"),
        read_only=False,
    ),
    Tool(
        "board_ng",
        gettext_lazy("NG の設定"),
        gettext_lazy("自分の NG の設定（人・ID・言葉）。"),
        _board_ng,
    ),
    Tool(
        "board_ng_set",
        gettext_lazy("NG を足す・外す"),
        gettext_lazy(
            "action=add で NG を足す。kind は word（word "
            "に言葉）・ident（word に ID、または thread と"
            "number で書き込みを指す）・person（thread "
            "と number で書き込みを指す。誰かは分からないまま"
            "保存）。"
            "action=remove で id の NG を外す。"
        ),
        _board_ng_set,
        {
            "action": {"type": "string", "enum": ["add", "remove"]},
            "kind": {"type": "string", "enum": ["word", "ident", "person"]},
            "word": {"type": "string"},
            "thread": {"type": "integer"},
            "number": {"type": "integer"},
            "id": {"type": "integer"},
        },
        ("action",),
        read_only=False,
    ),
    Tool(
        "found",
        gettext_lazy("建国"),
        gettext_lazy(
            "ランダムな形の島と勧められた首都で建国する（1人1島。島がないときだけ）。"
            "resources は地下資源 2 つまで（stone・iron_ore・"
            "coal など。鋼鉄には iron_ore と coal）。"
            "ほかの国がもう選んだ資源の数は api_get /api/founding/cells の resource_counts"
            "（nations は数えた国の数）。"
        ),
        _found,
        {
            "name": {"type": "string", "description": gettext_lazy("国名")},
            "resources": {"type": "array", "items": {"type": "string"}},
            "politics": {"type": "string", "enum": ["democracy", "authoritarian", "totalitarian"]},
            "head_of_state": {"type": "string", "enum": ["monarchy", "republic"]},
            "economy": {"type": "string", "enum": ["market", "mixed", "planned"]},
            "capital": {"type": "string", "description": gettext_lazy("首都の名前")},
            "currency": {"type": "string", "description": gettext_lazy("通貨の名前")},
            "currency_symbol": {"type": "string"},
            "leader": {"type": "string", "description": gettext_lazy("元首の名前")},
            "place_style": {"type": "string", "description": gettext_lazy("地名の作風")},
            "seed": {"type": "integer", "description": gettext_lazy("形の乱数の種")},
            "cell": {
                "type": "array",
                "items": {"type": "integer"},
                "description": gettext_lazy("世界マップの区画 [x, y]（省くと空きから選ぶ）"),
            },
        },
        ("name",),
        read_only=False,
    ),
    Tool(
        "api_get",
        gettext_lazy("API を読む"),
        gettext_lazy(
            "ほかの道具にない JSON API を読む（GET。/api/ で始まる場所だけ）。例: "
            "/api/islands/4/facilities/12（施設のページ）、/api/islands/4/facilities/12/book（施設の帳簿の推移）、/api/world/trade（世界の貿易）、/api/world/fleets（世界の艦隊）、/api/islands/4/military（軍。ほかの国には兵の総数と見えた艦隊）。"
        ),
        _api_get,
        {
            "path": {
                "type": "string",
                "description": gettext_lazy("/api/ で始まる場所（?の後ろも書ける）"),
            }
        },
        ("path",),
    ),
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}

# 人が見る画面（URL の名前）と、同じ中身を読み・同じことをする道具。画面を足したら、ここと道具を
# 合わせる（tests/server/test_ai_parity.py が、画面がすべて載っているか・道具があるか・画面の中身が
# 道具の答えにあるかを確かめる）。島の統計の画面（island_<page>）は report の page=<page>。
SCREENS: dict[str, tuple[str, ...]] = {
    "top": ("world", "rankings"),  # 島の一覧の表と歴代の記録は rankings
    "found": ("found",),
    "world": (
        "world",
        "api_get",
    ),  # 世界の貿易は api_get /api/world/trade、艦隊は /api/world/fleets
    "rankings": ("rankings",),
    "help": ("guide",),
    "help_hakoniwa": ("guide",),
    "help_start": ("guide",),
    "help_ai": ("guide",),  # guide(which=ai)
    "help_fx": ("guide",),  # guide(which=fx)
    "help_chain": ("guide",),  # guide(which=chain)。数の元は defs(section="facilities")
    "help_topics": ("guide",),  # 話題ごとの手引き（UI-123）は guide(which=general) と同じ文
    "help_topic": ("guide",),
    "terms": ("guide",),  # 利用規約は guide(which=terms)
    "island": ("summary", "map", "tile"),  # 地図の重ね表示は map の overlay
    "home": ("summary",),  # 今月すべきこと（todo）・注意・主な変化・国勢と貿易の 1 行・資源・出来事
    "turn_log": ("turn_log", "changes"),
    "island_economy": ("report", "stats"),
    "island_market": ("report",),
    "market_good": ("report", "api_get"),  # 品目のページ: 市場の report と品目の API
    "island_chain": ("report",),
    "island_facilities": ("report", "api_get"),  # 施設の帳簿の推移は api_get
    # 施設のページは api_get /api/islands/<島>/facilities/<番号>（出せる命令は actions）
    "facility_page": ("api_get", "tile", "set_orders"),
    "island_fiscal": ("report",),
    "island_households": ("report",),
    "island_finance": ("report",),
    "island_stocks": ("report", "add_order"),  # 取引所の命令は add_order
    "island_trade": ("report",),  # 概要（overview）と、いますべきこと（todo）・貿易の命令（orders）
    # 貿易のタブ（契約・貿易圏・船と港・海外の商人）は、どれも report の page=trade の一部
    "trade_contracts": ("report", "add_order", "set_orders"),
    "trade_blocs": ("report",),
    "trade_fleet": ("report",),
    "trade_merchant": ("report",),
    "island_fx": ("report",),
    "island_politics": ("report",),
    "island_plan": ("report",),
    "island_diplomacy": ("report",),
    "island_military": ("report",),
    "island_country": ("report", "country_set", "flag_set", "monument_image_set", "country_note"),
    "diary": ("diary", "diary_set"),
    # 命令のページ（UI-74）: 列は summary の orders。足す・消す・並べ替えは
    # add_order・remove_order・set_orders
    "island_orders": ("summary", "add_order", "remove_order", "set_orders"),
    "news": ("news",),
    "hall": ("hall", "hall_post"),
    "board": ("board_boards", "board_replies"),
    "board_forum": ("board", "board_new_thread"),
    "board_log": ("board",),
    "board_thread": ("board_thread", "board_post", "board_like", "board_report"),
    "board_search": ("board_search",),
    "board_notices": ("board_replies",),
    "board_ng": ("board_ng", "board_ng_set"),
    "letters": ("letters",),
    "letters_sent": ("letters",),
    "letter_new": ("send_letter",),
    "letter": ("read_letter",),
}
# AI の入り口が要らない画面（アカウントの画面。鍵は人が画面で作って AI に渡す）
# 国旗と自作の記念碑の画像（island_flag・monument_image）も要らない（report page=country の flag と
# monuments に、大きさや仮の絵かどうかがある）
NOT_FOR_AI = {
    "signup",
    "login",
    "logout",
    "account",
    "api_keys",
    "island_flag",
    "monument_image",
    "set_language",  # 画面の表示言語を保存する入り口
    "javascript-catalog",  # 画面の JS の訳（djangojs）を配る入り口。人の見る画面ではない
}


# --- 文にする ---------------------------------------------------------------------------


def _dump(data: Any) -> str:
    # gettext_lazy の値が混ざっても壊れないよう、JsonResponse と同じ DjangoJSONEncoder で
    # 文字列化する（素の json.dumps は lazy の代理オブジェクトを書けない）
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), cls=DjangoJSONEncoder)


def _html_text(page: str) -> str:
    """HTML を読みやすい文字にする（script と style は捨てる。tools/playtest/hk.py と同じ）。"""
    page = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", page)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|table|section|dt|dd)>", "\n", page)
    page = re.sub(r"(?i)</t[dh]>", "\t", page)
    page = re.sub(r"<[^>]+>", "", page)
    lines = [" ".join(html.unescape(line).split()) for line in page.splitlines()]
    return "\n".join(line for line in lines if line)


def _text(result: Any) -> str:
    text = result if isinstance(result, str) else _dump(result)
    if len(text) > TEXT_MAX:
        text = text[:TEXT_MAX] + gettext(
            "\n…（長いので {max} 字で切りました。範囲を絞って読んでください。report は"
            " sections で読む所を選べます）"
        ).format(max=TEXT_MAX)
    return text


# --- JSON-RPC ---------------------------------------------------------------------------


def _error(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _result(id_: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _call_tool(request: HttpRequest, params: dict[str, Any]) -> dict[str, Any]:
    tool = TOOLS_BY_NAME[params["name"]]
    args = params.get("arguments") or {}
    try:
        missing = [k for k in tool.required if k not in args]
        if missing:
            raise ToolError(
                gettext("{missing} が要ります").format(missing=gettext("・").join(missing))
            )
        text, is_error = _text(tool.run(request, args)), False
    except ToolError as e:
        text, is_error = str(e), True
    except (KeyError, TypeError, ValueError) as e:
        text, is_error = gettext("引数の形が正しくありません（{e}）").format(e=e), True
    except Exception:
        logger.exception(gettext("MCP の道具 %s でエラー"), tool.name)
        text, is_error = gettext("サーバーの中でエラーが起きました"), True
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def handle(request: HttpRequest, message: Any) -> dict[str, Any] | None:
    """JSON-RPC の1通に答える。通知（id のないもの）と、相手からの答えには None。"""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        id_ = message.get("id") if isinstance(message, dict) else None
        return _error(id_, -32600, gettext("JSON-RPC 2.0 の形ではありません"))
    if "method" not in message:  # 相手からの答え（こちらからは何も頼まないので捨てる）
        return None
    id_ = message.get("id")
    method = message["method"]
    params = message.get("params") or {}
    if "id" not in message:  # 通知（notifications/initialized など）
        return None
    if not isinstance(params, dict):
        return _error(id_, -32602, gettext("params はオブジェクトで送ってください"))
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return _result(
            id_,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            },
        )
    if method == "ping":
        return _result(id_, {})
    if method == "tools/list":
        return _result(id_, {"tools": _tool_specs()})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS_BY_NAME:  # 辞書や配列の名前も断る
            return _error(
                id_,
                -32602,
                gettext("道具 {name} はありません").format(name=str(name)[:60]),
            )
        if not isinstance(params.get("arguments") or {}, dict):
            return _error(id_, -32602, gettext("arguments はオブジェクトで送ってください"))
        return _result(id_, _call_tool(request, params))
    return _error(id_, -32601, gettext("{method} には答えられません").format(method=method))


def _json(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, safe=False, json_dumps_params={"ensure_ascii": False})


def _bad_origin(request: HttpRequest) -> bool:
    """ブラウザから別のサイトの名前で来た呼び出し（DNS の付け替えを使った攻撃を防ぐ）。"""
    origin = request.META.get("HTTP_ORIGIN")
    if not origin:
        return False
    return urlsplit(origin).netloc != request.get_host()


@csrf_exempt
def endpoint(request: HttpRequest) -> HttpResponse:
    """POST /mcp（Streamable HTTP。GET の SSE とセッションは使わないので、ほかの方法は 405）。"""
    if request.method != "POST":
        response = HttpResponse(status=405)
        response["Allow"] = "POST"
        return response
    if _bad_origin(request):
        return _json(_error(None, -32600, gettext("この Origin からは使えません")), status=403)
    version = request.META.get("HTTP_MCP_PROTOCOL_VERSION")
    if version and version not in PROTOCOL_VERSIONS:
        return _json(
            _error(
                None,
                -32600,
                gettext("MCP の版 {version} には対応していません").format(version=version),
            ),
            status=400,
        )
    if getattr(request, "api_key", None) is None:
        response = _json(
            _error(None, -32001, gettext("AI 用の鍵が要ります（Authorization: Bearer <鍵>）")),
            status=401,
        )
        response["WWW-Authenticate"] = 'Bearer realm="hakoniwa"'
        return response
    key = request.api_key
    try:
        message = jsonbody.loads(request.body or b"")
    except ValueError:
        wait = keys.charge(key, 1)
        if wait:
            return keys.over_limit_response(wait)
        return _json(_error(None, -32700, gettext("JSON として読めません")), status=400)
    # 実行の前に、メッセージの数を確かめて、枠をまとめて使う（断るなら 1 件も実行しない）
    batch = isinstance(message, list)  # まとめて送る形（2025-03-26 の版）
    max_batch = max(1, settings.HAKONIWA_MCP_MAX_BATCH)
    if batch and len(message) > max_batch:
        wait = keys.charge(key, 1)  # 断るだけの送信も、ただでは受けない
        if wait:
            return keys.over_limit_response(wait)
        return _json(
            _error(
                None,
                -32600,
                gettext("まとめ送信は 1 回に {max_batch} 件までです（{count} 件）").format(
                    max_batch=max_batch, count=len(message)
                ),
            ),
            status=400,
        )
    cost = max(1, len(message)) if batch else 1
    wait = keys.charge(key, cost)
    if wait:
        return keys.over_limit_response(wait, cost)
    if batch:
        if not message:
            return _json(
                _error(None, -32600, gettext("空のまとめ送信は受け付けません")), status=400
            )
        answers = [a for a in (handle(request, x) for x in message) if a is not None]
        return _json(answers) if answers else HttpResponse(status=202)
    answer = handle(request, message)
    if answer is None:
        return HttpResponse(status=202)
    return _json(answer)
