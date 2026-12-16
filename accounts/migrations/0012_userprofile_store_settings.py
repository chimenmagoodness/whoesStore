from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0011_userprofile_payment_options')]
    operations = [
        migrations.AddField('userprofile', 'store_currency', models.CharField(default='NGN', max_length=3)),
        migrations.AddField('userprofile', 'store_name', models.CharField(blank=True, max_length=120)),
        migrations.AddField('userprofile', 'store_description', models.CharField(blank=True, max_length=1000)),
        migrations.AddField('userprofile', 'store_contact_email', models.EmailField(blank=True, max_length=254)),
        migrations.AddField('userprofile', 'store_phone', models.CharField(blank=True, max_length=40)),
        migrations.AddField('userprofile', 'store_location', models.CharField(blank=True, max_length=160)),
        migrations.AddField('userprofile', 'store_hours', models.CharField(blank=True, max_length=500)),
        migrations.AddField('userprofile', 'store_announcement', models.CharField(blank=True, max_length=300)),
        migrations.AddField('userprofile', 'store_visible', models.BooleanField(default=True)),
    ]
