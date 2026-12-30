"""更新履歴の行に、同じ日の中の並びに使う時刻を足す。もうある行は空のまま（コミットから写した行は、
次の写し〔top.sync_updates〕がコミットの時刻で埋める）。空を許すので、この欄を知らない前の版に
戻しても、更新履歴の行を足せる。"""

import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("web", "0002_updatemark"),
    ]

    operations = [
        migrations.AddField(
            model_name="siteupdate",
            name="written",
            field=models.DateTimeField(
                blank=True, editable=False, null=True, verbose_name="書いた時刻"
            ),
        ),
        migrations.AlterField(
            model_name="siteupdate",
            name="written",
            field=models.DateTimeField(
                blank=True,
                default=django.utils.timezone.now,
                editable=False,
                null=True,
                verbose_name="書いた時刻",
            ),
        ),
        migrations.AlterModelOptions(
            name="siteupdate",
            options={
                "ordering": [
                    "-date",
                    models.OrderBy(models.F("written"), descending=True, nulls_first=True),
                    "id",
                ],
                "verbose_name": "更新履歴",
                "verbose_name_plural": "更新履歴",
            },
        ),
    ]
