from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0027_pro_plan_custom_domain'),
    ]

    operations = [
        migrations.AddField(
            model_name='adcampaign',
            name='keyword_match_type',
            field=models.CharField(
                choices=[('exact', 'Exact'), ('phrase', 'Phrase'), ('broad', 'Broad')],
                default='broad',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='adcampaign',
            name='negative_match_type',
            field=models.CharField(
                choices=[('exact', 'Exact'), ('phrase', 'Phrase'), ('broad', 'Broad')],
                default='phrase',
                max_length=8,
            ),
        ),
    ]