from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0008_usernotification'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='profile_type',
            field=models.CharField(
                choices=[
                    ('business', 'Business / Store'),
                    ('personal', 'Personal Brand'),
                    ('bookstore', 'Bookstore & Courses'),
                    ('portfolio', 'Portfolio / Hire Me'),
                ],
                default='business',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='skills',
            field=models.TextField(blank=True, help_text='Skills separated by commas or lines'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='experience',
            field=models.TextField(blank=True, help_text='Experience, work history, or portfolio highlights'),
        ),
        migrations.AddField(
            model_name='userprofile',
            name='is_hiring',
            field=models.BooleanField(default=False, help_text='Show that you are available for work'),
        ),
    ]
