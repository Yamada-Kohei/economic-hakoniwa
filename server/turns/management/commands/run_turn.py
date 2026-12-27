"""ターン更新: cron などから短い間隔で呼ぶ。次の更新時刻になっていなければ何もしない。

終わりの番号（公開サーバーの台本 hakoniwa-run-turn が見る）: 0 進んだか、することがない／1 失敗／
3 つまずいた所を外して進めた（GT-56。外した所は最後の行に書く）／4 失敗のうち、計算し直しても通らな
かった。失敗では、何も保存していない。
"""

from django.core.management.base import BaseCommand, CommandError

from hakoniwa_core.turn.rerun import GaveUp
from server.turns.services import TurnError, run_turn

RELIEVED, GAVE_UP = 3, 4


class Command(BaseCommand):
    help = "次の更新時刻になっていれば、世界を1ターン進める"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="時刻と一時停止を無視して進める")
        parser.add_argument(
            "--no-relief",
            action="store_true",
            help="計算がつまずいても、そこを外して計算し直さない（1 回だけ計算して止まる）",
        )

    def handle(self, *args, force: bool = False, no_relief: bool = False, **options):
        try:
            result = run_turn(force=force, guarded=not no_relief)
        except TurnError as e:
            raise CommandError(str(e)) from e
        except GaveUp as e:
            raise CommandError(str(e), returncode=GAVE_UP) from e
        suffix = f"（{result.seconds:.2f} 秒）" if result.ran else ""
        self.stdout.write(result.message + suffix)
        if result.relief:
            self.stdout.write(result.relief)
            raise SystemExit(RELIEVED)
