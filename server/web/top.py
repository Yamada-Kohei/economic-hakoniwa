"""トップの画面（島の一覧）の、順位の表のほかの中身: 最近の出来事と、管理人の書く欄（更新履歴・
管理人より・リンク集。server/web/top.yaml）。順位の表と歴代の記録は rankings.py。"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import date, datetime
from functools import cache
from pathlib import Path
from typing import Any

from django.db.models import Max, Q
from django.templatetags.static import static
from django.utils import timezone
from django.utils.translation import get_language, gettext

from hakoniwa_core.defs.yamlio import load_yaml
from server.turns.models import TurnLog
from server.web import display
from server.web.models import SiteUpdate, UpdateMark
from server.world import models as m

RECENT = 15  # 最近の出来事に出す行の数
# 最近の出来事を探すとき、まず見るターンの数。これで RECENT 行に足りなければ、全部のターンから探す
RECENT_TURNS = 3

# 最近の出来事に出す文の種類（新聞の見出しになるもの）。国債の発行・品切れ・施設の止まりなど、
# 毎ターンのように出る細かい文は島のターンログで読む。
# 名前が _ で終わるものは、その始まりの種類全部。
HEADLINES = (
    "island_founded",
    "island_renamed",
    "economy_started",
    "construction_done",
    "title_gained",
    "title_lost",
    "disaster_",
    "politics_demo",
    "politics_riot",
    "politics_rebellion",
    "riot_destroyed",
    "election_",
    "constitution_amended",
    "economy_changed",
    "nationalized_all",
    "transition_ended",
    "regime_kept",
    "mobilization_started",
    "leader_renamed",
    "capital_rebuilt",
    "bank_failed_",
    "bank_liquidated",
    "bond_default",
    "facility_bankrupt",
    "firm_bankrupt",
    "famine_flight",
    "famine_flight_jobless",
    "population_starved",
    "population_hunger_deaths",
    "trade_started",
    "bloc_created",
    "bloc_joined",
    "bloc_left",
    "embargo_set",
    "aid_sent",
    "fx_peg_broken",
    "anchor_changed",
    "settlement_grew",
    "anniversary_founding",
    "milestone_population",
    "milestone_gdp",
)


def headline_filter(kinds: tuple[str, ...] = HEADLINES) -> Q:
    q = Q()
    for kind in kinds:
        q |= Q(kind__startswith=kind) if kind.endswith("_") else Q(kind=kind)
    return q


def recent_events(world: m.World, limit: int = RECENT) -> list[dict[str, Any]]:
    """全部の島の最近の出来事（新しい順）。文は島のターンログと同じ。

    ログは何十万行にもなるので、先に直近の RECENT_TURNS ターンだけを見る（島とターンの索引が効く）。
    新しいターンから順に並べるので、そこで limit 行そろえば全部から探したのと同じ結果になる。"""
    rows = (
        TurnLog.objects.filter(headline_filter(), island__world=world)
        .select_related("island")
        .order_by("-turn", "-id")
    )
    logs = list(rows.filter(turn__gt=world.turn - RECENT_TURNS)[:limit])
    if len(logs) < limit:
        logs = list(rows[:limit])
    names = {log.island_id: log.island.name for log in logs}
    out = []
    for log, entry in zip(logs, display.log_entries(logs), strict=True):
        out.append({**entry, "island": log.island_id, "name": names[log.island_id]})
    return out


# 更新履歴は SiteUpdate（管理画面で足す・直す・隠す）。コミットの文に「更新履歴: 〜」の行を
# 書くと、反映（migrate）のたびに sync_updates がその行を写す。top.yaml の updates も同じく写す
# （git の記録より前の分）。並びは SiteUpdate の ordering（日付の新しい順。同じ日の中は、書いた
# 時刻の新しい順）。
UPDATE_MARKS = ("更新履歴:", "更新履歴：")  # 半角と全角のコロン
UPDATES = 30  # /api/world に出す件数
UPDATES_OPEN = 10  # トップの画面にすぐ見せる件数。残りは、たたんだ欄の中に出す
UPDATES_PAGE = 200  # トップの画面に置く件数（たたんだ欄の分も入れて）
UPDATE_NEW_DAYS = 7  # この日数のうちの更新履歴に NEW! の印を付ける


@cache
def _yaml() -> dict[str, Any]:
    path = Path(__file__).with_name("top.yaml")
    return load_yaml(path.read_text(encoding="utf-8")) or {}


BANNER = "img/banner-88x31.svg"  # 当サイトのバナー（88×31。server/static/img/）


def banner_html(request) -> str:
    """ほかのサイトに貼ってもらう、当サイトのバナーの HTML（このサイトの住所で書く）。"""
    home = request.build_absolute_uri("/")
    image = request.build_absolute_uri(static(BANNER))
    name = gettext("経済版箱庭諸国")
    return f'<a href="{home}"><img src="{image}" width="88" height="31" alt="{name}"></a>'


def site_jsonld(request) -> str:
    """検索エンジンにサイトの名前を教える構造化データ（schema.org の WebSite、UI-113）。

    `<script type="application/ld+json">` の中身。実行される JavaScript ではないので
    CSP の script-src には当たらない。`<` などは \\u の形にして、文の中から script を
    閉じられないようにする。
    """
    data = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": gettext("経済版箱庭諸国"),
        "url": request.build_absolute_uri("/"),
        "inLanguage": get_language() or "ja",
    }
    text = json.dumps(data, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _in_language(row: dict[str, Any], key: str) -> str:
    """top.yaml の欄 key の文を、今の言語で（`message_en` のように書いた欄。なければ日本語）。"""
    lang = (get_language() or "ja").split("-")[0]
    return str(row.get(f"{key}_{lang}") or row.get(key) or "")


def site_notes(limit: int = UPDATES) -> dict[str, Any]:
    """管理人の書く欄: 更新履歴（管理画面。新しい limit 件）・管理人より・リンク集（top.yaml）。"""
    data = _yaml()
    links = []
    for row in data.get("links") or []:
        link = {"title": _in_language(row, "title"), "url": row["url"]}
        if row.get("note"):
            link["note"] = _in_language(row, "note")
        links.append(link)
    return {"updates": updates(limit), "message": _in_language(data, "message"), "links": links}


def page_notes() -> dict[str, Any]:
    """トップの画面の、管理人の書く欄。更新履歴は、すぐ見せる updates と、たたんだ欄に入れる
    older_updates に分ける。"""
    notes = site_notes(UPDATES_PAGE)
    rows = notes["updates"]
    return {**notes, "updates": rows[:UPDATES_OPEN], "older_updates": rows[UPDATES_OPEN:]}


def updates(limit: int = UPDATES) -> list[dict[str, Any]]:
    today = timezone.localdate()
    rows = SiteUpdate.objects.filter(hidden=False)[:limit]
    return [
        {
            "date": row.date.isoformat(),
            "text": row.text,
            "new": (today - row.date).days < UPDATE_NEW_DAYS,
        }
        for row in rows
    ]


# 更新のお知らせ（UI-96）: 見ていない更新履歴があれば、ログインした人が最初に開いた画面に1度だけ
# 窓で出す。どこまで見たかは UpdateMark に更新履歴の番号で持つ。まだ印のない人（この仕組みの前から
# いる人と、新しく登録した人）には、NEW! の印が付く UPDATE_NEW_DAYS 日のうちで、登録した日より
# 後の更新だけを出す。
NEWS_LIMIT = 10  # 窓に出す行の数（残りはトップの更新履歴へ）


def unseen_updates(user) -> dict[str, Any] | None:
    """まだ見ていない更新履歴（新しい順に NEWS_LIMIT 件まで）と、見たことにする番号（last）。
    見ていないものがなければ None。"""
    if not user.is_authenticated:
        return None
    last = UpdateMark.objects.filter(user=user).values_list("last_update", flat=True).first()
    rows = SiteUpdate.objects.filter(hidden=False)
    if last is None:
        today = timezone.localdate()
        since = max(
            today.toordinal() - UPDATE_NEW_DAYS + 1,
            timezone.localtime(user.date_joined).date().toordinal(),
        )
        rows = rows.filter(date__gte=date.fromordinal(since))
    else:
        rows = rows.filter(id__gt=last)
    total = rows.count()
    if not total:
        return None
    shown = rows[:NEWS_LIMIT]
    newest = SiteUpdate.objects.aggregate(m=Max("id"))["m"] or 0
    return {
        "rows": [{"date": r.date.isoformat(), "text": r.text} for r in shown],
        "more": max(total - NEWS_LIMIT, 0),
        "last": newest,
    }


def mark_updates_seen(user, last: int) -> int:
    """更新履歴を last の番号まで見たことにする（戻すことはしない）。いまの印を返す。"""
    newest = SiteUpdate.objects.aggregate(m=Max("id"))["m"] or 0
    last = max(0, min(int(last), newest))
    mark, _ = UpdateMark.objects.get_or_create(user=user, defaults={"last_update": last})
    if mark.last_update < last:
        mark.last_update = last
        mark.save(update_fields=["last_update"])
    return mark.last_update


def sync_updates() -> int:
    """git の記録の「更新履歴:」の行と top.yaml の updates を、まだ写していなければ写す。
    写した数を返す。管理画面で直した・隠した行はそのまま（key で見分ける）。"""
    found = git_updates()
    _fill_written(found)
    for row in _yaml().get("updates") or []:
        text = str(row["text"])
        digest = hashlib.sha1(f"{row['date']}|{text}".encode()).hexdigest()
        found.append({"key": f"yaml:{digest}", "date": str(row["date"]), "text": text})
    known = set(SiteUpdate.objects.filter(key__isnull=False).values_list("key", flat=True))
    texts = set(SiteUpdate.objects.values_list("text", flat=True))
    # 遊ぶ人に見せる日付は本番に入った日。コミットの日はその前のことがあるので、
    # 一度でも写した後の新しい行は今日（写した日＝反映した日）にそろえる。
    # 初めて写すとき（表が空）は、昔の行をコミットの日のまま並べる。
    first_sync = not any(k.startswith("git:") for k in known)
    today = timezone.localdate()
    # 同じ「更新履歴:」の行は、まとめたコミット（squash の文に前のコミットの行が残る）など
    # いくつものコミットに載る。update_fixes で直した行は写した文が変わっているので、元の文・
    # 200 字で切った形・直した後の文のどれかがもうあれば、同じ行として写さない（2026-12-08、
    # #854 と #859 に載った工場の行が、「。」を足した後に 2 回出た）
    reworded = _rewordings()
    new = []
    for r in found:
        forms = {r["text"], r["text"][:200]}
        forms |= {reworded[f] for f in forms if f in reworded}
        if r["key"] in known or forms & texts:
            continue
        texts |= forms
        day = date.fromisoformat(r["date"])
        if not first_sync and r["key"].startswith("git:"):
            day = max(day, today)
        new.append(SiteUpdate(key=r["key"], date=day, text=r["text"][:200], written=r.get("at")))
    SiteUpdate.objects.bulk_create(new, ignore_conflicts=True)
    _apply_update_fixes()
    _hide_repeated_texts()
    return len(new)


def _fill_written(found: list[dict[str, Any]]) -> None:
    """コミットから写した行のうち、書いた時刻が空の行（この欄のなかった版で写した行）を、コミットの
    時刻で埋める。時刻の空の行だけを読むので、埋め終わった後は、コミットが増えても重くならない。"""
    empty = SiteUpdate.objects.filter(written__isnull=True, key__startswith="git:")
    when = {r["key"]: r.get("at") for r in found}
    rows = [row for row in empty if when.get(row.key)]
    for row in rows:
        row.written = when[row.key]
    SiteUpdate.objects.bulk_update(rows, ["written"], batch_size=500)


def _rewordings() -> dict[str, str]:
    """top.yaml の update_fixes のうち文を直す物: 元の文 → 直した文（200 字まで）。"""
    return {
        str(fix["text"]): str(fix["to"])[:200]
        for fix in _yaml().get("update_fixes") or []
        if fix.get("to")
    }


def _hide_repeated_texts() -> None:
    """見せている行のうち同じ文の物は、いちばん先に写した行だけ残して隠す（直した結果で同じ文に
    なった行や、前に 2 回写してしまった行）。"""
    seen: set[str] = set()
    repeated = []
    for row_id, text in (
        SiteUpdate.objects.filter(hidden=False).order_by("id").values_list("id", "text")
    ):
        if text in seen:
            repeated.append(row_id)
        seen.add(text)
    if repeated:
        SiteUpdate.objects.filter(id__in=repeated).update(hidden=True)


def _apply_update_fixes() -> None:
    """top.yaml の update_fixes: 写した行のうち、遊ぶ人に関係のない行を隠し（hide）、
    今の動きとずれた行を直す（to）。元の文のままの行にだけ効くので、管理画面で直した行は
    そのまま。行は key で見分けるので、直した後に同じコミットから写し直すことはない。"""
    for fix in _yaml().get("update_fixes") or []:
        rows = SiteUpdate.objects.filter(text=str(fix["text"]))
        if fix.get("hide"):
            rows.filter(hidden=False).update(hidden=True)
        elif fix.get("to"):
            rows.update(text=str(fix["to"])[:200])


def git_updates() -> list[dict[str, Any]]:
    """git の記録から、「更新履歴:」の行を持つコミットを読む（git がない・記録がないときは空）。"""
    root = Path(__file__).resolve().parents[2]
    try:
        out = subprocess.run(
            ["git", "log", "--fixed-strings", "--grep=更新履歴", "--format=%x1e%H%x1f%cI%x1f%B"],
            cwd=root,
            capture_output=True,
            # Windows では既定の文字コードが cp932 で、日本語の記録を読めず stdout が None になる
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_git_updates(out)


def parse_git_updates(log: str) -> list[dict[str, Any]]:
    """git log（%x1e%H%x1f%cI%x1f%B）の出力から、コミットと行の番号（key）・コミットの時刻（at）・
    その日付（JST の日）・「更新履歴:」の行の文を取り出す。"""
    out = []
    for record in log.split("\x1e"):
        parts = record.split("\x1f", 2)
        if len(parts) != 3:
            continue
        sha, when, body = parts
        try:
            day = datetime.fromisoformat(when.strip()).astimezone(timezone.get_current_timezone())
        except ValueError:
            continue
        lines = [line.strip() for line in body.splitlines()]
        for i, line in enumerate(lines):
            mark = next((m for m in UPDATE_MARKS if line.startswith(m)), None)
            text = line[len(mark) :].strip() if mark else ""
            if text:
                key = f"git:{sha.strip()}:{i}"
                out.append({"key": key, "at": day, "date": day.date().isoformat(), "text": text})
    return out
