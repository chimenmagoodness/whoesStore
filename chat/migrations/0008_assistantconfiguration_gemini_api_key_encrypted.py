from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0007_storequestionanswer'),
    ]

    operations = [
        migrations.AddField(
            model_name='assistantconfiguration',
            name='gemini_api_key_encrypted',
            field=models.TextField(blank=True),
        ),
    ]
