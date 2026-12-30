"""画面の試験（tests/web）に共通の後片づけ。英語で開いた画面の言葉を、同じプロセスで後に回る試験
（計算の側の試験も）に残さない。片付けの flush で消えた掲示板の板も戻す。"""

from tests.server.conftest import django_db_setup as django_db_setup  # noqa: F401
from tests.server.conftest import language_is_reset as language_is_reset  # noqa: F401
from tests.server.conftest import sample_islands as sample_islands  # noqa: F401
