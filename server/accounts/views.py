"""登録とログインと、AI 用の鍵の画面。

同じ IP からの重複登録は game.yaml の accounts の設定に従って止めます。IP はそのまま残さず、
サーバーの秘密鍵で混ぜたハッシュにして、remember_days 日だけ持ちます（管理画面で消せます）。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext

from server.accounts import keys
from server.accounts.clientip import client_ip
from server.accounts.forms import ReleaseForm, RenameForm, SignupForm
from server.accounts.models import ApiKey, SignupQuotaLock, SignupRecord
from server.game import get_game
from server.world.models import Island
from server.world.services import release_by_owner, release_problem

logger = logging.getLogger(__name__)


def ip_hash(ip: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), ip.encode(), hashlib.sha256).hexdigest()


def _signup_blocked(ip_key: str, limit: int) -> bool:
    """この接続元から登録できる数に達しているか。接続元が分からないときは止めない。"""
    if limit <= 0 or not ip_key:
        return False
    counts = SignupRecord.objects.filter(ip_hash=ip_key).aggregate(
        extra=Sum("extra"),
        recent=Count("pk", filter=Q(created_at__gte=_since())),
    )
    return counts["recent"] >= limit + (counts["extra"] or 0)


def _lock_signup_quota() -> None:
    # 初回も同じ行を使う。取引の最初に書くことで、PostgreSQL は行、SQLite は書き込みの鎖を取る。
    SignupQuotaLock.objects.bulk_create(
        [SignupQuotaLock(name="signup")],
        update_conflicts=True,
        update_fields=["name"],
        unique_fields=["name"],
    )


def _since():
    return timezone.now() - timedelta(days=get_game().config.get("accounts.remember_days"))


def signup(request: HttpRequest) -> HttpResponse:
    is_post = request.method == "POST"
    if is_post:  # 古い記録は、登録を受けるときにまとめて消す
        SignupRecord.objects.filter(created_at__lt=_since(), extra=0).delete()
    limit = get_game().config.get("accounts.signups_per_ip")
    ip = client_ip(request) if limit > 0 or is_post else ""
    if limit > 0 and not ip:
        logger.warning(
            "接続元の IP が読めないので、登録の数を数えません（HAKONIWA_CLIENT_IP_HEADER=%s）",
            settings.HAKONIWA_CLIENT_IP_HEADER,
        )
    ip_key = ip_hash(ip) if ip else ""
    blocked = _signup_blocked(ip_key, limit)
    form = SignupForm(request.POST or None)
    if is_post and not blocked and form.is_valid():
        with transaction.atomic():
            if limit > 0 and ip_key:
                _lock_signup_quota()
                blocked = _signup_blocked(ip_key, limit)
            if not blocked:
                user = form.save()
                if ip_key:
                    SignupRecord.objects.create(ip_hash=ip_key, user=user)
        if not blocked:
            login(request, user)
            return redirect("found")
    return render(request, "accounts/signup.html", {"form": form, "blocked": blocked})


@login_required
def account(request):
    """アカウントの画面: ログイン名とパスワードを変える、国を手放す。どれも今のパスワードで
    確かめる。

    ログイン名は公開の画面に出るので、ここで変えれば国のページなどの名前も変わる。国を手放すと島は
    無人の島として残り、続けて建国の画面へ進める（運営の手を借りずにやり直せるように）。
    """
    user = request.user
    island = Island.objects.filter(owner=user).select_related("world").order_by("id").first()
    action = request.POST.get("action") if request.method == "POST" else None
    data = request.POST
    rename = RenameForm(user, data if action == "rename" else None, prefix="rename")
    password = PasswordChangeForm(user, data if action == "password" else None, prefix="password")
    release = (
        ReleaseForm(user, island, data if action == "release" else None, prefix="release")
        if island
        else None
    )
    problem = release_problem(island, user) if island else ""
    if action == "rename" and rename.is_valid():
        user.username = rename.cleaned_data["username"]
        user.save(update_fields=["username"])
        messages.success(
            request, gettext("ログイン名を「{name}」に変えました。").format(name=user.username)
        )
        return redirect("account")
    if action == "password" and password.is_valid():
        password.save()
        update_session_auth_hash(request, password.user)  # 変えた本人はログインしたままにする
        messages.success(request, gettext("パスワードを変えました。"))
        return redirect("account")
    if action == "release" and release is not None and not problem and release.is_valid():
        with transaction.atomic():
            release_by_owner(island, user)
        messages.success(
            request,
            gettext("{name}を手放しました。新しい国を建てられます。").format(name=island.name),
        )
        return redirect("found")
    context = {
        "rename": rename,
        "password": password,
        "release": release,
        "island": island,
        "problem": problem,
    }
    return render(request, "accounts/account.html", context)


@login_required
def api_keys(request):
    """AI 用の鍵の画面: 作る・取り消す・一覧（server/accounts/keys.py）。

    鍵そのものは作ったときに1度だけ出す。
    """
    token = None
    error = ""
    if request.method == "POST":
        if request.POST.get("action") == "revoke":
            try:
                keys.revoke(request.user, int(request.POST.get("key", "")))
            except ValueError:
                pass
            return redirect("api_keys")
        if keys.active_keys(request.user).count() >= keys.MAX_KEYS:
            error = gettext(
                "鍵は {limit} つまでです。使っていない鍵を取り消してから作ってください。"
            ).format(limit=keys.MAX_KEYS)
        else:
            _, token = keys.issue(request.user, request.POST.get("name", ""))
    context = {
        "keys": ApiKey.objects.filter(user=request.user),
        "token": token,
        "error": error,
        "name_max": keys.NAME_MAX,
        "max_keys": keys.MAX_KEYS,
        "mark_turns": keys.MARK_TURNS,
        "calls_per_minute": settings.HAKONIWA_AI_CALLS_PER_MINUTE,
        "base_url": request.build_absolute_uri("/").rstrip("/"),
        "island": Island.objects.filter(owner=request.user).order_by("id").first(),
    }
    return render(request, "accounts/api_keys.html", context)
