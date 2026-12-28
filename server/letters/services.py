"""手紙（画面では「公電」）を送る・読む決まり。画面（views.py）と JSON API（api.py）の両方が使う。

送れるのは自分の島を持つ人だけで、差出人は自分の島（1アカウント1島）。読めるのは差出人の島と
宛先の島の持ち主だけ。送りすぎの歯止めに、1つの島が 24 時間に送れる数を設定
（HAKONIWA_LETTERS_PER_DAY）で決める。
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, QuerySet
from django.utils import timezone
from django.utils.translation import gettext

from server.accounts import keys as account_keys
from server.letters.models import Letter, PushOutbox, PushSubscription
from server.turns.models import TurnLog
from server.world.models import Island

SUBJECT_MAX = Letter._meta.get_field("subject").max_length
BODY_MAX = Letter._meta.get_field("body").max_length
PAGE_SIZE = 30  # 一覧の1ページの通数
LETTER_LOG = "letter_received"  # 届いたことを宛先の島のターンログに残す行の種類


class LetterError(Exception):
    """手紙を送れないわけ。text は画面と API にそのまま出し、status は API の HTTP の状態にする。"""

    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.text = text
        self.status = status


def own_island(user) -> Island | None:
    """ログインした人の島（1アカウント1島）。なければ None。"""
    if not user.is_authenticated:
        return None
    return Island.objects.select_related("world").filter(owner=user).order_by("id").first()


def _letters() -> QuerySet[Letter]:
    return Letter.objects.filter(hidden=False).select_related("sender", "recipient", "author")


def inbox(island: Island) -> QuerySet[Letter]:
    """島に届いた手紙（新しい順）。"""
    return _letters().filter(recipient=island)


def sent_box(island: Island) -> QuerySet[Letter]:
    """島から送った手紙（新しい順）。"""
    return _letters().filter(sender=island)


def unread_count(island: Island) -> int:
    return Letter.objects.filter(recipient=island, hidden=False, read_at__isnull=True).count()


def visible_letter(user, letter_id: int) -> Letter | None:
    """差出人の島か宛先の島の持ち主に見せる1通。ほかの人と、非表示の手紙は None。"""
    if not user.is_authenticated:
        return None
    letter = _letters().filter(pk=letter_id).first()
    if letter is None or user.id not in (letter.sender.owner_id, letter.recipient.owner_id):
        return None
    return letter


def open_letter(user, letter: Letter) -> None:
    """宛先の島の持ち主が開いたら既読にする（差出人が開いても変えない）。"""
    if letter.read_at is not None or letter.recipient.owner_id != user.id:
        return
    letter.read_at = timezone.now()
    Letter.objects.filter(pk=letter.pk, read_at__isnull=True).update(read_at=letter.read_at)


@transaction.atomic
def send_letter(user, sender: Island, to: int, subject: str, body: str) -> Letter:
    """自分の島（sender）から、番号 to の島へ送る。送れなければ LetterError。"""
    subject, body = subject.strip(), body.strip()
    # 同じ島からの送信を直列にする。最初に書き込みのロックを取り、SQLite でも
    # 2件が同時に重複の検査を通らないようにする（持ち主の値は変えない）。
    Island.objects.filter(pk=sender.pk).update(owner_id=F("owner_id"))
    if to == sender.id:
        raise LetterError(gettext("自分の島には送れません"))
    recipient = Island.objects.filter(pk=to, world=sender.world).first()
    if recipient is None:
        raise LetterError(gettext("番号 {number} の島はありません").format(number=to))
    if recipient.owner_id is None and not settings.HAKONIWA_LETTERS_TO_UNOWNED:
        raise LetterError(gettext("この島には持ち主がいません"))  # 読む人がいない（見本の島など）
    if not subject:
        raise LetterError(gettext("件名を書いてください"))
    if len(subject) > SUBJECT_MAX:
        raise LetterError(
            gettext("件名は {limit} 字までです（いまは {count} 字）").format(
                limit=SUBJECT_MAX, count=len(subject)
            )
        )
    if not body:
        raise LetterError(gettext("本文を書いてください"))
    if len(body) > BODY_MAX:
        raise LetterError(
            gettext("本文は {limit} 字までです（いまは {count} 字）").format(
                limit=BODY_MAX, count=len(body)
            )
        )
    limit = settings.HAKONIWA_LETTERS_PER_DAY
    now = timezone.now()
    if Letter.objects.filter(
        sender=sender,
        recipient=recipient,
        subject=subject,
        body=body,
        sent_at__gte=now - timedelta(minutes=1),
    ).exists():
        raise LetterError(gettext("同じ公電を続けて送ろうとしています"), status=409)
    since = now - timedelta(days=1)
    if Letter.objects.filter(sender=sender, sent_at__gte=since).count() >= limit:
        raise LetterError(
            gettext(
                "1つの島から送れる公電は 24 時間に {limit} 通までです。"
                "しばらく待ってから送ってください"
            ).format(limit=limit),
            status=429,
        )
    letter = Letter.objects.create(
        sender=sender,
        recipient=recipient,
        author=user,
        subject=subject,
        body=body,
        turn=sender.world.turn,
    )
    # 宛先の島のターンログにも残す（W-39）。行は持ち主だけに見せる（display.PRIVATE_SERVER_LOGS）
    TurnLog.objects.create(
        island=recipient,
        turn=letter.turn,
        kind=LETTER_LOG,
        args={
            "letter": letter.id,
            "sender": sender.name,
            "sender_id": sender.id,
            "subject": subject,
        },
    )
    if (
        recipient.owner_id is not None
        and PushSubscription.objects.filter(user_id=recipient.owner_id).exists()
        and not account_keys.is_ai_island(recipient)
    ):
        PushOutbox.objects.create(user_id=recipient.owner_id, letter=letter)
    return letter


def unanswered_to_unowned(world_id: int) -> QuerySet[Letter]:
    """持ち主のいない島（NPC ユーザー）に届いて、まだ返していない公電（古い順）。一人用で
    HAKONIWA_LETTERS_TO_UNOWNED が入のときだけ届く。"""
    return (
        _letters()
        .filter(recipient__world_id=world_id, recipient__owner__isnull=True, read_at__isnull=True)
        .order_by("id")
    )


@transaction.atomic
def reply_as_unowned(letter: Letter, body: str) -> Letter:
    """持ち主のいない島（NPC ユーザー）から、届いた公電 letter に決まった形の返電を送り、元の公電を
    読んだ印にする（2026-12-05。NPC ユーザーは自由な文を読まないので、申し込みは契約と条約の命令で
    受ける、と返す）。書いた人は空（author なし）。送りすぎの歯止めは受けない（届いた数だけ
    返す）。"""
    recipient, sender = letter.sender, letter.recipient
    reply = Letter.objects.create(
        sender=sender,
        recipient=recipient,
        author=None,
        subject=reply_subject(letter.subject),
        body=body.strip()[:BODY_MAX],
        turn=sender.world.turn,
    )
    TurnLog.objects.create(
        island=recipient,
        turn=reply.turn,
        kind=LETTER_LOG,
        args={
            "letter": reply.id,
            "sender": sender.name,
            "sender_id": sender.id,
            "subject": reply.subject,
        },
    )
    Letter.objects.filter(pk=letter.pk).update(read_at=timezone.now())
    return reply


def reply_subject(subject: str) -> str:
    """返電の件名（「Re: 」を1つだけ付け、長さの上限に収める）。"""
    if subject.startswith("Re: "):
        return subject
    return ("Re: " + subject)[:SUBJECT_MAX]
