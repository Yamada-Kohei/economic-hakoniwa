"""不具合・要望の報告の画面写真（1 枚）と Steam 版の口: 要望の種類、PNG・JPEG だけを頭のバイトで
確かめて 3MB・縦横 4096 まで受けること、管理者だけが写真を見られること、Steam 版はログインなしで
install・IP ごとの歯止めがかかり、自分の報告の状態と返事を読めること。"""

from __future__ import annotations

import base64
import json
import struct
import zlib

import pytest
from django.contrib.auth.models import User
from django.test import Client

from server.feedback import services
from server.feedback.models import BugReport, ReportShot
from tests.server.test_feedback import URL, _player, _post

pytestmark = pytest.mark.django_db

STEAM = "/api/steam/bug-reports"
INSTALL = "0123456789abcdef0123456789abcdef"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width: int = 2, height: int = 3, pad: int = 0) -> bytes:
    """決まった縦横の PNG（中身は 1 色。pad は大きさを増やす余白）。"""
    raw = b"".join(b"\x00" + b"\x10\x20\x30" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw))
    if pad:
        out += _chunk(b"tEXt", b"x" * pad)
    return out + _chunk(b"IEND", b"")


def jpeg(width: int = 4, height: int = 5) -> bytes:
    """頭と SOF だけの JPEG（画面の写真の確かめは、頭のバイトと縦横だけを見る）。"""
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _steam(who=None, **body):
    body.setdefault("install", INSTALL)
    body.setdefault("text", "Steam 版の不具合")
    return (who or Client()).post(STEAM, json.dumps(body), content_type="application/json")


def test_request_kind_and_a_screenshot_through_the_browser_window(world):
    client, user, _ = _player(world)
    res = _post(client, text="こうしてほしい", kind="request", screenshot=b64(png(5, 7)))
    assert res.status_code == 201
    report = BugReport.objects.get(pk=res.json()["id"])
    assert report.kind == "request" and report.get_kind_display() == "要望（こうしてほしい）"
    shot = report.shot
    assert (shot.content_type, shot.width, shot.height) == ("image/png", 5, 7)
    assert bytes(shot.data) == png(5, 7)
    # data URL の頭が付いていても、JPEG でも受ける。写真なしの報告には写真の行を作らない
    res = _post(client, text="JPEG", screenshot="data:image/jpeg;base64," + b64(jpeg(30, 20)))
    assert res.status_code == 201
    assert BugReport.objects.get(pk=res.json()["id"]).shot.content_type == "image/jpeg"
    assert _post(client, text="写真なし").status_code == 201
    assert ReportShot.objects.count() == 2
    # 本人に返す一覧に写真は入れない
    assert "screenshot" not in json.dumps(client.get(URL).json())
    html = client.get("/").content.decode()
    assert 'name="shot"' in html and 'value="request"' in html and "不具合・要望を送る" in html


def test_screenshot_is_checked_by_its_first_bytes_and_size(world, settings):
    client, _, _ = _player(world)
    settings.HAKONIWA_BUG_REPORTS_PER_DAY = 100
    bad = {
        "GIF": b64(b"GIF89a" + b"\x00" * 30),
        "HTML": b64(b"<html><script>alert(1)</script></html>"),
        "拡張子だけ PNG のような文": b64(b"not a png at all"),
        "PNG の頭だけ": b64(b"\x89PNG\r\n\x1a\n"),
        "JPEG の頭だけ": b64(b"\xff\xd8\xff\xe0\x00\x02"),
        "縦横ゼロ": b64(png(0, 0)),
        "横が 4097": b64(png(4097, 1)),
        "縦が 4097": b64(png(1, 4097)),
        "base64 でない": "***",
    }
    for name, shot in bad.items():
        res = _post(client, text=name, screenshot=shot)
        assert res.status_code in (400, 413), name
    assert _post(client, text="数", screenshot=123).status_code == 400
    assert (
        _post(client, text="大きい", screenshot=b64(png(2, 2, pad=3 * 1024 * 1024))).status_code
        == 413
    )
    assert _post(client, text="縦横の上限ちょうど", screenshot=b64(png(4096, 1))).status_code == 201
    assert BugReport.objects.count() == 1  # 断った報告は残らない


def test_oversized_body_is_refused_before_it_is_read(world):
    client, _, _ = _player(world)
    huge = json.dumps({"text": "x", "screenshot": "A" * (services.BODY_MAX + 10)})
    res = client.post(URL, huge, content_type="application/json")
    assert res.status_code == 413 and not BugReport.objects.exists()
    res = client.post(URL, "not json", content_type="application/json")
    assert res.status_code == 400
    res = client.post(URL, "[1]", content_type="application/json")
    assert res.status_code == 400


def test_only_admins_can_see_the_screenshot(world):
    client, _, _ = _player(world)
    number = _post(client, text="写真を見る", screenshot=b64(png(2, 2))).json()["id"]
    plain = _post(client, text="写真なし").json()["id"]
    boss = Client()
    boss.force_login(User.objects.create_superuser("shot-boss", password="a-long-pass-123"))
    res = boss.get(f"/admin/feedback/bugreport/{number}/shot/")
    assert res.status_code == 200 and res["Content-Type"] == "image/png"
    assert res.content == png(2, 2) and res["X-Content-Type-Options"] == "nosniff"
    assert boss.get(f"/admin/feedback/bugreport/{plain}/shot/").status_code == 404
    page = boss.get(f"/admin/feedback/bugreport/{number}/change/").content.decode()
    assert f"/admin/feedback/bugreport/{number}/shot/" in page and "2×2" in page
    assert boss.get("/admin/feedback/bugreport/").status_code == 200
    # 報告した本人も、ログインしていない人も、管理者でなければ見られない
    assert client.get(f"/admin/feedback/bugreport/{number}/shot/").status_code == 302
    assert Client().get(f"/admin/feedback/bugreport/{number}/shot/").status_code == 302


def test_steam_report_needs_no_login_and_records_install_and_client(world):
    res = _steam(
        kind="request",
        version="1.2.3",
        client={
            "os": "Windows 11",
            "gpu": "x" * 1000,
            "nested": {"a": 1},
            "install": "偽",
            "ip": "偽",
        },
        screenshot=b64(png(3, 3)),
    )
    assert res.status_code == 201
    body = res.json()
    report = BugReport.objects.get(pk=body["id"])
    assert str(report.pk) in body["message"]
    assert report.user is None and report.via == "steam" and report.kind == "request"
    assert report.version == "1.2.3" and report.shot.width == 3
    ctx = report.context
    assert ctx["install"] == INSTALL and ctx["os"] == "Windows 11"
    assert len(ctx["gpu"]) == services.FIELD_MAX and ctx["nested"] == '{"a": 1}'
    assert ctx["ip"] != "偽" and "127.0.0.1" not in json.dumps(ctx)  # IP はそのまま残さない
    assert ctx["server_version"] == report.context["server_version"]
    # CSRF の印も要らない（ブラウザからの送りではない）
    strict = Client(enforce_csrf_checks=True)
    assert _steam(strict, text="CSRF なし").status_code == 201


def test_steam_report_rejects_bad_input(world):
    for body in (
        {"install": "short"},
        {"install": INSTALL.upper()},
        {"install": "g" * 32},
        {"install": None},
        {"text": ""},
        {"text": "x" * 2001},
        {"kind": "zzz"},
        {"text": 1},
        {"screenshot": b64(b"GIF89a....")},
    ):
        assert _steam(**body).status_code == 400, body
    assert Client().post(STEAM, "[]", content_type="application/json").status_code == 400
    assert not BugReport.objects.exists()


def test_steam_report_limits_per_install_and_per_ip(world, settings):
    assert _steam(text="同じ").status_code == 201
    dup = _steam(text="同じ")
    assert dup.status_code == 429 and "報告済み" in dup.json()["error"]
    assert _steam(text="2").status_code == 201
    assert _steam(text="3").status_code == 201
    assert _steam(text="4").status_code == 429  # 1 分に 3 件まで
    # 別の install は別に数える
    other = "f" * 32
    assert _steam(install=other, text="別の機械").status_code == 201
    # 24 時間の数は install ごと
    BugReport.objects.update(created_at=BugReport.objects.first().created_at.replace(year=2000))
    settings.HAKONIWA_BUG_REPORTS_PER_DAY = 1
    assert _steam(text="5").status_code == 201
    assert _steam(text="6").status_code == 429
    # IP ごと: 古い報告は数えず、install を替えても同じ接続元は止まる
    settings.HAKONIWA_BUG_REPORTS_PER_DAY = 100
    settings.HAKONIWA_STEAM_REPORTS_PER_IP_DAY = 2
    BugReport.objects.update(created_at=BugReport.objects.first().created_at.replace(year=2000))
    assert _steam(install="1" * 32, text="a").status_code == 201
    assert _steam(install="2" * 32, text="b").status_code == 201
    res = _steam(install="3" * 32, text="c")
    assert res.status_code == 429 and "接続元" in res.json()["error"]
    # 違う接続元は別
    other_ip = Client(REMOTE_ADDR="203.0.113.7")
    assert _steam(other_ip, install="4" * 32, text="d").status_code == 201


def test_steam_reporter_reads_status_and_reply_of_own_install_only(world):
    number = _steam(text="返事がほしい").json()["id"]
    other = _steam(install="e" * 32, text="別の人").json()["id"]
    web, _, _ = _player(world)
    web_number = _post(web, text="ブラウザの報告").json()["id"]
    BugReport.objects.filter(pk=number).update(status="working", reply="直しています")
    rows = Client().get(STEAM, {"install": INSTALL}).json()["reports"]
    assert [r["id"] for r in rows] == [number]
    assert rows[0]["status_name"] == "対応中" and rows[0]["reply"] == "直しています"
    assert rows[0] == services.view(BugReport.objects.get(pk=number))
    assert "note" not in rows[0] and "context" not in rows[0]
    assert [r["id"] for r in Client().get(STEAM, {"install": "e" * 32}).json()["reports"]] == [
        other
    ]
    assert Client().get(STEAM, {"install": "d" * 32}).json()["reports"] == []
    assert web_number not in [
        r["id"] for r in Client().get(STEAM, {"install": INSTALL}).json()["reports"]
    ]
    assert Client().get(STEAM).status_code == 400
    assert Client().get(STEAM, {"install": "zz"}).status_code == 400
    assert Client().put(STEAM).status_code == 405
