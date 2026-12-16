from django.db import migrations


def seed_advertising_inventory(apps, schema_editor):
    AdvertisingPackage = apps.get_model('payments', 'AdvertisingPackage')
    AdvertisingPlacement = apps.get_model('payments', 'AdvertisingPlacement')

    AdvertisingPlacement.objects.get_or_create(
        slug='homepage',
        defaults={
            'name': 'Homepage sponsored placements',
            'description': 'Sponsored campaigns displayed on the homepage.',
            'is_active': True,
            'requires_moderation': True,
        },
    )

    packages = [
        ('Starter', 7, '10000.00', 1),
        ('Growth', 14, '20000.00', 2),
        ('Featured', 30, '30000.00', 3),
    ]
    for name, duration_days, price, display_order in packages:
        AdvertisingPackage.objects.get_or_create(
            name=name,
            duration_days=duration_days,
            currency='NGN',
            defaults={
                'description': f'{duration_days}-day sponsored campaign package.',
                'price': price,
                'pricing_model': 'fixed',
                'is_active': True,
                'display_order': display_order,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0020_seller_ad_balance'),
    ]

    operations = [
        migrations.RunPython(seed_advertising_inventory, migrations.RunPython.noop),
    ]
