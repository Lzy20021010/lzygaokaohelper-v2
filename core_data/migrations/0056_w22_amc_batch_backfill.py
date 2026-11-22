from django.db import migrations


def backfill_amc_batch(apps, schema_editor):
    AdmissionCode = apps.get_model('core_data', 'AdmissionCode')
    AdmissionMajorCode = apps.get_model('core_data', 'AdmissionMajorCode')
    order = ('BK', 'ZK', 'ZT')
    for ac in AdmissionCode.objects.all().only('id', 'batch').iterator():
        codes = [c.strip().upper() for c in str(ac.batch or '').split(',') if c.strip()]
        codes = [c for c in codes if c in order]
        if not codes:
            continue
        target = 'ZK' if 'ZK' in codes else codes[0]
        AdmissionMajorCode.objects.filter(admission_code_id=ac.id, batch='').update(batch=target)


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [('core_data', '0055_alter_admissionmajorgroup_options_and_more')]
    operations = [migrations.RunPython(backfill_amc_batch, noop)]
