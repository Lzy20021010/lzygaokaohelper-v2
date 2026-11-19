# -*- coding: utf-8 -*-
from django.db import migrations


def forwards(apps, schema_editor):
    Profile = apps.get_model('workflow', 'StudentProfile')
    for p in Profile.objects.all().only('id', 'preferences').iterator():
        prefs = p.preferences
        if not isinstance(prefs, dict):
            continue
        meta = prefs.get('metadata')
        if not isinstance(meta, dict) or meta.get('batch') != 'JC':
            continue
        meta['batch'] = 'ZK'
        prefs['metadata'] = meta
        Profile.objects.filter(pk=p.pk).update(preferences=prefs)


def backwards(apps, schema_editor):
    Profile = apps.get_model('workflow', 'StudentProfile')
    for p in Profile.objects.all().only('id', 'preferences').iterator():
        prefs = p.preferences
        if not isinstance(prefs, dict):
            continue
        meta = prefs.get('metadata')
        if not isinstance(meta, dict) or meta.get('batch') != 'ZK':
            continue
        meta['batch'] = 'JC'
        prefs['metadata'] = meta
        Profile.objects.filter(pk=p.pk).update(preferences=prefs)


class Migration(migrations.Migration):

    dependencies = [
        ('workflow', '0025_payment_refund_of'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
