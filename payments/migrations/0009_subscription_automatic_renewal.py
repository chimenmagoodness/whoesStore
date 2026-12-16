from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0008_plan_limits_and_commission_snapshot'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscription',
            name='automatic_renewal',
            field=models.BooleanField(default=False),
        ),
    ]
