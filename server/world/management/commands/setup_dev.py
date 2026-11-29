from django.core.management import call_command
from django.core.management.base import BaseCommand

from server.world.services import create_dev_sample_world


class Command(BaseCommand):
    help = "開発用の準備: DB を作り、サンプルの世界がなければ作る"

    def handle(self, *args, **options) -> None:
        call_command("migrate", interactive=False, verbosity=0)
        self.stdout.write("DB を準備しました")
        world = create_dev_sample_world()
        if world is not None:
            self.stdout.write(
                f"世界（ターン {world.turn}）に島を {world.islands.count()} 個作りました"
            )
        self.stdout.write(
            "python manage.py runserver で起動し、http://127.0.0.1:8000/ を開いてください"
        )
