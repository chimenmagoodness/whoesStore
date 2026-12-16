from django.db import migrations


def enable_pro_custom_domain(apps, schema_editor):
    SubscriptionPlan = apps.get_model('payments', 'SubscriptionPlan')
    SubscriptionPlan.objects.filter(slug='pro').update(custom_domain=True)


def disable_pro_custom_domain(apps, schema_editor):
    SubscriptionPlan = apps.get_model('payments', 'SubscriptionPlan')
    SubscriptionPlan.objects.filter(slug='pro').update(custom_domain=False)


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0026_recommended_products_placement'),
    ]

    operations = [
        migrations.RunPython(enable_pro_custom_domain, disable_pro_custom_domain),
    ]