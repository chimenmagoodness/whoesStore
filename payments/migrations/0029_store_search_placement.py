from django.db import migrations


def create_store_search_placement(apps, schema_editor):
    placement_model = apps.get_model('payments', 'AdvertisingPlacement')
    placement_model.objects.update_or_create(
        slug='store_search',
        defaults={
            'name': 'Store search results',
            'description': 'Keyword-targeted sponsored stores.',
            'is_active': True,
            'requires_moderation': True,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0028_adcampaign_keyword_match_types'),
    ]

    operations = [
        migrations.RunPython(create_store_search_placement, migrations.RunPython.noop),
    ]