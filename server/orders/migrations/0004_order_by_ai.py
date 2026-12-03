from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0003_orderqueuelock"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="by_ai",
            field=models.BooleanField(default=False, verbose_name="AI が入れた"),
        ),
    ]
