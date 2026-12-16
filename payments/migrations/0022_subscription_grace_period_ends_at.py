from datetime import timedelta

from django.db import migrations, models


def backfill_grace_deadlines(apps, schema_editor):
    Subscription = apps.get_model('payments', 'Subscription')
    for subscription in Subscription.objects.filter(
        status='grace_period',
        grace_period_ends_at__isnull=True,
    ).iterator():
        if not subscription.current_period_end:
            continue
        grace_started_at = max(
            subscription.last_failed_payment_at or subscription.current_period_end,
            subscription.current_period_end,
        )
        if grace_started_at:
            subscription.grace_period_ends_at = grace_started_at + timedelta(days=7)
            subscription.save(update_fields=['grace_period_ends_at'])


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0021_seed_advertising_packages'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscription',
            name='grace_period_ends_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_grace_deadlines, migrations.RunPython.noop),
    ]
