from django.db import migrations, models


def add_recommended_products_placement(apps, schema_editor):
    Placement = apps.get_model('payments', 'AdvertisingPlacement')
    Placement.objects.get_or_create(
        slug='recommended_products',
        defaults={
            'name': 'Recommended products',
            'description': 'Relevant sponsored products in product detail recommendations.',
            'is_active': True,
            'requires_moderation': True,
        },
    )


def remove_recommended_products_placement(apps, schema_editor):
    Placement = apps.get_model('payments', 'AdvertisingPlacement')
    Placement.objects.filter(slug='recommended_products', campaigns__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('payments', '0025_alter_advertisingplacement_slug'),
    ]

    operations = [
        migrations.AlterField(
            model_name='advertisingplacement',
            name='slug',
            field=models.SlugField(
                help_text='Display locations: homepage, product_discovery, product_search, recommended_products, store_discovery, storefront.',
                max_length=50,
                unique=True,
            ),
        ),
        migrations.RunPython(
            add_recommended_products_placement,
            remove_recommended_products_placement,
        ),
    ]
