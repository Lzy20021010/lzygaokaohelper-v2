from django.db import migrations, models


def forwards(apps, schema_editor):
    """存量把单值 exam_type 搬进 exam_types：GK/VE 各自成列表，空值按「两类都服务」处理。"""
    ServiceProduct = apps.get_model('workflow', 'ServiceProduct')
    for product in ServiceProduct.objects.all():
        old = (product.exam_type or '').strip().upper()
        product.exam_types = [old] if old in ('GK', 'VE') else ['GK', 'VE']
        product.save(update_fields=['exam_types'])


class Migration(migrations.Migration):

    dependencies = [
        ('workflow', '0022_serviceproduct_alter_student_exam_province_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='serviceproduct',
            name='exam_types',
            field=models.JSONField(default=list, verbose_name='适用考试类型'),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
        migrations.RemoveField(model_name='serviceproduct', name='exam_type'),
        migrations.RemoveField(model_name='serviceproduct', name='price'),
    ]
