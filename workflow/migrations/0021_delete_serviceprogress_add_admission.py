from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workflow', '0020_plan_last_exported_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='student',
            name='final_admission_school',
            field=models.CharField(blank=True, max_length=100, null=True, verbose_name='最终录取院校'),
        ),
        migrations.AddField(
            model_name='student',
            name='final_admission_major_name',
            field=models.CharField(blank=True, max_length=100, null=True, verbose_name='最终录取专业'),
        ),
        migrations.DeleteModel(
            name='ServiceProgress',
        ),
    ]
