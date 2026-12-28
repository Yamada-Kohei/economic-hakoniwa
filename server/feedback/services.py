"""不具合・要望の報告を受ける決まり。画面・JSON API・MCP・Steam 版が同じものを使う。

自動で添えるのは、報告した人の島・ターン・ゲームの版・直前に出した命令（サーバーが知っているもの）と、
画面が送る開いていた画面の URL・ブラウザ・画面の大きさ・直近の JavaScript のエラー。画面が送る値は
長さを切り、決まった項目だけ受ける。同じ人の連投の歯止めに、24 時間の数・1 分の数・同じ文の重ねての
報告を断る。

画面の写真は 1 枚だけ付けられる（PNG か JPEG を base64 で。3MB・縦横 4096 まで）。
Steam 版はログインがないので、機械ごとの印（install。32 字の 16 進）と接続元の IP で歯止めをかける。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import struct
import subprocess
from datetime import timedelta
from functools import cache
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext

from server.feedback.models import BugReport, ReportShot
from server.turns.services import get_world
from server.world.models import Island

TEXT_MAX = 2000
KINDS = {k for k, _ in BugReport.KIND_CHOICES}
VIAS = {"web", "api", "mcp"}  # Steam 版は submit_steam が "steam" で受ける
PER_MINUTE = 3  # 1 分に送れる数
JS_ERRORS = 5  # 添える JavaScript のエラーの数
JS_ERROR_KEYS = ("message", "source", "line", "page", "at")
FIELD_MAX = 300
LAST_ORDERS = 5  # 添える直前の命令の数
SHOT_MAX_BYTES = 3 * 1024 * 1024  # 画面の写真の大きさ（中身のバイト）
SHOT_MAX_SIDE = 4096  # 画面の写真の縦横
BODY_MAX = 5 * 1024 * 1024  # 報告の JSON の本文の上限（写真の base64 が 3MB の 4/3 倍＋文字）
INSTALL_RE = re.compile(r"[0-9a-f]{32}")
STEAM_CLIENT_KEYS = 20  # Steam 版が自由に添えられる項目の数
PAYLOAD_MAX = 500  # 命令の中身をそのまま添える長さ（これより長ければ省く）


class ReportError(Exception):
    """報告を受けられないわけ。text は画面と API にそのまま出し、status は API の HTTP の状態。"""

    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.text = text
        self.status = status


@cache
def game_version() -> str:
    """動いているゲームの版（git のコミットの頭 12 字。HAKONIWA_VERSION があればそれ）。"""
    if settings.HAKONIWA_VERSION:
        return settings.HAKONIWA_VERSION[:40]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=settings.BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() or "unknown"


def _short(value: Any, limit: int = FIELD_MAX) -> str:
    """文字にして長さを切る（PostgreSQL が受けない NUL 文字は除く）。"""
    return str(value if value is not None else "").replace("\x00", "")[:limit]


def clean_client(client: Any) -> dict[str, Any]:
    """画面が送ってきた添え物から、決まった項目だけを、長さを切って取り出す。"""
    if not isinstance(client, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("viewport", "user_agent", "language"):
        if client.get(key):
            out[key] = _short(client[key])
    errors = client.get("js_errors")
    if isinstance(errors, list):
        rows = []
        for e in errors[-JS_ERRORS:]:
            if isinstance(e, dict):
                rows.append(
                    {k: _short(e.get(k)) for k in ("message", "source", "line", "page", "at")}
                )
        if rows:
            out["js_errors"] = rows
    return out


def last_orders(island: Island | None) -> list[dict[str, Any]]:
    """直前に出した命令（新しい順に LAST_ORDERS 件。中身が大きければ種類だけ）。"""
    if island is None:
        return []
    rows = []
    for o in island.orders.order_by("-id")[:LAST_ORDERS]:
        payload = (
            o.payload
            if len(json.dumps(o.payload, ensure_ascii=False)) <= 500
            else "（長いので省略）"
        )
        rows.append(
            {
                "kind": o.kind,
                "payload": payload,
                "status": o.status,
                "reason": o.reason,
                "at": o.created_at.isoformat(timespec="seconds"),
            }
        )
    return rows


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """JPEG の縦横（SOF の印から読む）。読めなければ None。"""
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # 詰め物
            i += 1
            continue
        if marker in (0x01, *range(0xD0, 0xD9)):  # 長さのない印
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if marker in range(0xC0, 0xD0) and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > n:
                return None
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None


def clean_shot(raw: Any) -> tuple[bytes, str, int, int] | None:
    """画面の写真（base64。data:image/…;base64, の頭は付いていてもよい）を確かめる。

    返すのは (中身, 形式, 横, 縦)。空なら None。PNG か JPEG だけを、頭のバイトで確かめて受け、
    SHOT_MAX_BYTES・SHOT_MAX_SIDE を超えるもの、壊れたものは ReportError にする。
    """
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise ReportError(gettext("画面の写真は base64 の文字で送ってください"))
    text = raw.strip()
    if text.startswith("data:"):
        text = text.partition(",")[2]
    if len(text) > SHOT_MAX_BYTES * 4 // 3 + 16:
        raise ReportError(gettext("画面の写真が大きすぎます（3MB まで）"), 413)
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ReportError(gettext("画面の写真を base64 として読めません")) from None
    if len(data) > SHOT_MAX_BYTES:
        raise ReportError(gettext("画面の写真が大きすぎます（3MB まで）"), 413)
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and len(data) >= 24:
        kind, (width, height) = "image/png", struct.unpack(">II", data[16:24])
    elif data[:3] == b"\xff\xd8\xff" and (size := _jpeg_size(data)) is not None:
        kind, (width, height) = "image/jpeg", size
    else:
        raise ReportError(gettext("画面の写真は PNG か JPEG だけです"))
    if not (0 < width <= SHOT_MAX_SIDE and 0 < height <= SHOT_MAX_SIDE):
        raise ReportError(
            gettext("画面の写真の縦横は %(side)s までです（いまは %(w)s×%(h)s）")
            % {"side": SHOT_MAX_SIDE, "w": width, "h": height}
        )
    return data, kind, width, height


def _check_text(text: Any, kind: Any) -> tuple[str, str]:
    text = (text or "").replace("\x00", "").strip()
    if not text:
        raise ReportError(gettext("何が起きたかを書いてください"))
    if len(text) > TEXT_MAX:
        raise ReportError(
            gettext("{limit} 字までです（いまは {count} 字）").format(
                limit=TEXT_MAX, count=len(text)
            )
        )
    if kind and kind not in KINDS:
        raise ReportError(
            gettext("種類は {kinds} のどれかです").format(kinds=gettext("・").join(sorted(KINDS)))
        )
    return text, kind or ""


def _create(shot, **fields) -> BugReport:
    report = BugReport.objects.create(**fields)
    if shot is not None:
        data, content_type, width, height = shot
        ReportShot.objects.create(
            report=report, data=data, content_type=content_type, width=width, height=height
        )
    return report


def submit(
    user,
    text: str,
    kind: str = "",
    url: str = "",
    client: Any = None,
    via: str = "web",
    screenshot: Any = None,
) -> BugReport:
    """報告を 1 件受ける。受けられなければ ReportError。screenshot は画面の写真（base64、任意）。"""
    text, kind = _check_text(text, kind)
    shot = clean_shot(screenshot)
    via = via if via in VIAS else "web"
    now = timezone.now()
    mine = BugReport.objects.filter(user=user)
    if mine.filter(created_at__gte=now - timedelta(minutes=1)).count() >= PER_MINUTE:
        raise ReportError(gettext("続けて送りすぎです。少し待ってください"), 429)
    limit = settings.HAKONIWA_BUG_REPORTS_PER_DAY
    if mine.filter(created_at__gte=now - timedelta(days=1)).count() >= limit:
        raise ReportError(
            gettext("報告は 24 時間に {limit} 件までです。しばらく待ってください").format(
                limit=limit
            ),
            429,
        )
    same = mine.filter(text=text, created_at__gte=now - timedelta(days=1)).first()
    if same is not None:
        raise ReportError(
            gettext("同じ内容を報告済みです（報告番号 {number}）").format(number=same.pk), 429
        )
    island = Island.objects.filter(owner=user).select_related("world").first()
    world = island.world if island is not None else get_world()
    context = clean_client(client)
    context["last_orders"] = last_orders(island)
    return _create(
        shot,
        user=user,
        island=island,
        world_turn=world.turn if world is not None else None,
        kind=kind,
        text=text,
        url=_short(url),
        version=game_version(),
        via=via,
        context=context,
    )


def view(report: BugReport) -> dict[str, Any]:
    """API に出す 1 件（送った本人が読む分）。"""
    return {
        "id": report.pk,
        "status": report.status,
        "status_name": report.get_status_display(),
        "kind": report.kind,
        "text": report.text,
        "version": report.version,
        "created_at": report.created_at.isoformat(timespec="seconds"),
        "reply": report.reply,
        "replied_at": (
            report.replied_at.isoformat(timespec="seconds") if report.replied_at else None
        ),
    }


def ip_mark(ip: str) -> str:
    """IP を数える印（そのままは残さず、サイトの秘密の鍵を混ぜた短い要約にする）。"""
    return hashlib.sha256(f"{settings.SECRET_KEY}|{ip}".encode()).hexdigest()[:16]


def clean_steam_client(client: Any) -> dict[str, Any]:
    """Steam 版が添える自由な辞書を、項目数と長さを切って取り出す（入れ子は文字にする）。"""
    if not isinstance(client, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in list(client.items())[:STEAM_CLIENT_KEYS]:
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, default=str)
        out[_short(key, 40)] = _short(value)
    return out


def check_install(install: Any) -> str:
    """遊んでいる機械ごとの印（32 字の 16 進）。形が違えば ReportError。"""
    if not isinstance(install, str) or not INSTALL_RE.fullmatch(install):
        raise ReportError(gettext("install は 32 字の 16 進（0-9・a-f）で送ってください"))
    return install


def submit_steam(
    text: str,
    kind: str,
    install: Any,
    version: Any,
    client: Any,
    screenshot: Any,
    ip: str,
) -> BugReport:
    """Steam 版からの報告を 1 件受ける（ログインなし。user は None、via は steam）。

    歯止めは install ごとに 1 分 PER_MINUTE 件・24 時間 HAKONIWA_BUG_REPORTS_PER_DAY 件・
    同じ文は断る、接続元の IP ごとに 24 時間 HAKONIWA_STEAM_REPORTS_PER_IP_DAY 件。
    """
    text, kind = _check_text(text, kind)
    install = check_install(install)
    shot = clean_shot(screenshot)
    now = timezone.now()
    steam = BugReport.objects.filter(via="steam")
    mine = steam.filter(context__install=install)
    if mine.filter(created_at__gte=now - timedelta(minutes=1)).count() >= PER_MINUTE:
        raise ReportError(gettext("続けて送りすぎです。少し待ってください"), 429)
    limit = settings.HAKONIWA_BUG_REPORTS_PER_DAY
    if mine.filter(created_at__gte=now - timedelta(days=1)).count() >= limit:
        raise ReportError(
            gettext("報告は 24 時間に {limit} 件までです。しばらく待ってください").format(
                limit=limit
            ),
            429,
        )
    same = mine.filter(text=text, created_at__gte=now - timedelta(days=1)).first()
    if same is not None:
        raise ReportError(
            gettext("同じ内容を報告済みです（報告番号 {number}）").format(number=same.pk), 429
        )
    mark = ip_mark(ip)
    per_ip = settings.HAKONIWA_STEAM_REPORTS_PER_IP_DAY
    if steam.filter(context__ip=mark, created_at__gte=now - timedelta(days=1)).count() >= per_ip:
        raise ReportError(gettext("この接続元からの報告が多すぎます。しばらく待ってください"), 429)
    context = clean_steam_client(client)
    context.update(install=install, ip=mark, server_version=game_version())
    return _create(
        shot,
        user=None,
        kind=kind,
        text=text,
        version=_short(version, 40),
        via="steam",
        context=context,
    )
