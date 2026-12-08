from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("application", "0010_order_variant_name_potteryvariant_order_variant_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="pottery",
            name="is_removed",
            field=models.BooleanField(default=False),
        ),
    ]
