"""コミットの「更新履歴:」の行と top.yaml の updates を、トップの更新履歴へ写す。

migrate のたびにも同じことをする（server/web/apps.py）。"""

from django.core.management.base import BaseCommand
from django.utils.translation import gettext, gettext_lazy

from server.web import top


class Command(BaseCommand):
    help = gettext_lazy("コミットの「更新履歴:」の行を、トップの更新履歴へ写す")

    def handle(self, *args, **options):
        count = top.sync_updates()
        self.stdout.write(gettext("更新履歴を {count} 行写しました").format(count=count))
