"""命令の保存。中身の検証はコア（hakoniwa_core.orders.check_order）に任せる。"""

from __future__ import annotations

from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver

from server.world.models import Island


class OrderQueueLock(models.Model):
    """命令の列を守る鎖。島の行を使う公電などの保存とは独立させる。"""

    island = models.OneToOneField(Island, primary_key=True, on_delete=models.CASCADE)

    def __str__(self) -> str:
        return str(self.island_id)


@receiver(post_save, sender=Island)
def _create_order_queue_lock(
    sender: type[Island], instance: Island, created: bool, raw: bool, using: str, **kwargs: object
) -> None:
    if created and not raw:
        OrderQueueLock.objects.using(using).create(island_id=instance.pk)


class Order(models.Model):
    STATUS_CHOICES = [("pending", "待ち"), ("done", "実行済み"), ("failed", "失敗")]

    island = models.ForeignKey(Island, on_delete=models.CASCADE, related_name="orders")
    seq = models.IntegerField("順番")
    kind = models.CharField("種類", max_length=64)
    payload = models.JSONField("中身", default=dict, blank=True)
    status = models.CharField("状態", max_length=16, choices=STATUS_CHOICES, default="pending")
    reason = models.CharField("失敗の理由", max_length=64, blank=True, default="")
    reason_args = models.JSONField("理由の文の引数", default=dict, blank=True)
    executed_turn = models.IntegerField("実行したターン", null=True, blank=True)
    # AI 用の鍵（MCP・API）で入れた命令か。命令の列で「AI」の印を出す（Steam 版の AI をつなぐ窓）
    by_ai = models.BooleanField("AI が入れた", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = "命令"
        ordering = ["island", "seq", "id"]

    def __str__(self) -> str:
        return f"{self.island} #{self.seq} {self.kind}"
