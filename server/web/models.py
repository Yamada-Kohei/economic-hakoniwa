"""トップの画面のアクセスカウンタ（個人サイトの伝統）。

数えるのはトップの画面を開いた人だけ。同じ人がその日のうちに開き直しても数えない。接続元は
そのまま残さず、日付とサーバーの秘密鍵で混ぜたハッシュにして、今日と昨日の分だけ持つ
（server/web/counter.py）。キリ番を踏んだ人（ログインしている人だけ）と、トップの画面の
更新履歴も持つ。ゲームの計算には関わらない。
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy


class AccessCounter(models.Model):
    """カウンタの合計（name ごとに1行。今はトップの画面の top だけ）。"""

    name = models.CharField(gettext_lazy("名前"), max_length=32, primary_key=True)
    total = models.BigIntegerField(gettext_lazy("これまでのお客様の数"), default=0)
    since = models.DateField(gettext_lazy("数え始めた日"), auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = gettext_lazy("アクセスカウンタ")

    def __str__(self) -> str:
        return f"{self.name}: {self.total}"


class Visit(models.Model):
    """その日に数えたお客様（同じ人の開き直しを数えないため）。今日と昨日の分だけ残す。"""

    day = models.DateField(gettext_lazy("日"))
    digest = models.CharField(gettext_lazy("見分け（接続元のハッシュ）"), max_length=64)
    number = models.BigIntegerField(gettext_lazy("何人目のお客様か"))
    seen = models.DateTimeField(
        gettext_lazy("最後に開いた時刻"), null=True
    )  # 閲覧中の人数を数えるため

    class Meta:
        verbose_name = verbose_name_plural = gettext_lazy("その日のお客様")
        constraints = [
            models.UniqueConstraint(fields=["day", "digest"], name="web_visit_once_a_day")
        ]
        indexes = [models.Index(fields=["day"])]

    def __str__(self) -> str:
        return gettext("{day} {number} 人目").format(day=self.day, number=self.number)


class KiribanGetter(models.Model):
    """キリ番を踏んだ人（ログインしている人だけ。名前と国名は踏んだときのもの）。管理画面で消せる。"""

    number = models.BigIntegerField(gettext_lazy("番号"), unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=gettext_lazy("アカウント"),
        null=True,
        on_delete=models.SET_NULL,
    )
    name = models.CharField(gettext_lazy("名前"), max_length=150)
    island_name = models.CharField(gettext_lazy("国名"), max_length=100, blank=True)
    at = models.DateTimeField(gettext_lazy("踏んだ時刻"), auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = gettext_lazy("キリ番ゲッター様")
        ordering = ["-number"]

    def __str__(self) -> str:
        return f"{self.number} {self.name}"


class SiteUpdate(models.Model):
    """トップの画面の更新履歴の1行。管理画面で足す・直す・隠すができる。

    遊ぶ人に見える変更のコミットに書いた「更新履歴: 〜」の行は、反映（migrate）のたびに
    ここへ写す（key で見分け、一度写した行は管理画面で直しても上書きしない）。"""

    date = models.DateField(gettext_lazy("日付"))
    text = models.CharField(gettext_lazy("内容"), max_length=200)
    hidden = models.BooleanField(gettext_lazy("隠す"), default=False)
    key = models.CharField(
        gettext_lazy("写した元"),
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    # 同じ日の中を新しい順に並べるための時刻。コミットから写した行はコミットの時刻、管理画面で足した
    # 行は足した時刻。この欄のなかった版で写した行は空で、次の反映で埋める（top.sync_updates）
    written = models.DateTimeField(
        gettext_lazy("書いた時刻"), null=True, blank=True, editable=False, default=timezone.now
    )

    class Meta:
        verbose_name = verbose_name_plural = gettext_lazy("更新履歴")
        # 同じコミットの行は、書いた順（写した順の番号）
        ordering = ["-date", models.F("written").desc(nulls_first=True), "id"]

    def __str__(self) -> str:
        return f"{self.date} {self.text}"


class UpdateMark(models.Model):
    """遊ぶ人が、更新履歴（SiteUpdate）のどこまでを「更新のお知らせ」の窓で見たか。

    窓は、見ていない更新履歴があるときだけ、最初に開いた画面に1度出す。"""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="update_mark"
    )
    last_update = models.PositiveIntegerField(gettext_lazy("見た更新履歴の番号（id）"), default=0)

    class Meta:
        verbose_name = verbose_name_plural = gettext_lazy("更新のお知らせを見た印")

    def __str__(self) -> str:
        return f"{self.user} {self.last_update}"
