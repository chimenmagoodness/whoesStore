from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0010_userprofile_subscriber_description_and_more')]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='accepted_payment_methods',
            field=models.CharField(default='stripe', help_text='Comma-separated configured checkout options', max_length=250),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='payment_instructions',
            field=models.TextField(blank=True, max_length=1200),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='payment_links',
            field=models.TextField(blank=True, help_text='One customer-facing payment link per line as Label | https://...', max_length=2000),
        ),
    ]
