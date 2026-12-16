from django.db import migrations


def set_plan_link_limits(apps, schema_editor):
    SubscriptionPlan = apps.get_model('payments', 'SubscriptionPlan')
    SubscriptionPlan.objects.filter(slug='free').update(max_links=1)


class Migration(migrations.Migration):
    dependencies = [('payments', '0009_subscription_automatic_renewal')]

    operations = [migrations.RunPython(set_plan_link_limits, migrations.RunPython.noop)]
