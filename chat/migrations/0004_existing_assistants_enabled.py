from django.db import migrations


def create_existing_assistants(apps, schema_editor):
    Profile = apps.get_model('accounts', 'UserProfile')
    AssistantConfiguration = apps.get_model('chat', 'AssistantConfiguration')
    for profile_id in Profile.objects.values_list('id', flat=True).iterator():
        AssistantConfiguration.objects.get_or_create(seller_id=profile_id, defaults={'enabled': True})


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [('chat', '0003_assistantconfiguration_storefaq')]
    operations = [migrations.RunPython(create_existing_assistants, noop_reverse)]
