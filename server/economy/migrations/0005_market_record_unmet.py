# 市場の記録に、買えなかった量を足す（W-365）

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("economy", "0004_market_record_groups"),
    ]

    operations = [
        migrations.AddField(
            model_name="marketrecord",
            name="unmet",
            field=models.BigIntegerField(blank=True, null=True, verbose_name="買えなかった量"),
        ),
    ]
