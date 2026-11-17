import datetime

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workflow', '0023_product_exam_types_drop_price'),
    ]

    operations = [
        # 产品表当前 0 行：给一次性默认值后 preserve_default=False，列最终为 NOT NULL 且无默认
        migrations.AddField(
            model_name='serviceproduct',
            name='valid_year',
            field=models.PositiveIntegerField(db_index=True, default=2026, verbose_name='有效招生年份'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='serviceproduct',
            name='order_start_date',
            field=models.DateField(default=datetime.date(2026, 1, 1), verbose_name='有效接单开始时间'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='serviceproduct',
            name='order_end_date',
            field=models.DateField(default=datetime.date(2026, 12, 31), verbose_name='有效接单结束时间'),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name='serviceproduct',
            name='name',
            field=models.CharField(max_length=60, verbose_name='产品名称'),
        ),
        migrations.AddConstraint(
            model_name='serviceproduct',
            constraint=models.UniqueConstraint(
                fields=('name', 'valid_year'), name='uniq_product_name_year',
            ),
        ),
        migrations.RemoveField(
            model_name='serviceorder',
            name='service_type',
        ),
    ]
