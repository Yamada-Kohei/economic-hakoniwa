import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("economy", "0005_market_record_unmet"),
        ("world", "0008_official_anchor_seed"),
    ]

    operations = [
        migrations.CreateModel(
            name="BlocMarketRecord",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("turn", models.IntegerField(verbose_name="ターン")),
                ("bloc", models.IntegerField(verbose_name="貿易圏の番号")),
                ("good", models.CharField(max_length=64, verbose_name="財")),
                ("currency", models.BigIntegerField(verbose_name="決済通貨の島の番号")),
                ("price", models.BigIntegerField(verbose_name="値段")),
                ("volume", models.BigIntegerField(verbose_name="約定した量")),
                ("demand", models.BigIntegerField(verbose_name="買いたかった量")),
                ("supply", models.BigIntegerField(verbose_name="売りたかった量")),
                (
                    "world",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bloc_market_records",
                        to="world.world",
                    ),
                ),
            ],
            options={
                "verbose_name": "貿易圏の市場の記録",
                "verbose_name_plural": "貿易圏の市場の記録",
                "indexes": [
                    models.Index(
                        fields=["world", "good", "turn"], name="economy_blo_world_i_fe33f4_idx"
                    )
                ],
            },
        ),
    ]
