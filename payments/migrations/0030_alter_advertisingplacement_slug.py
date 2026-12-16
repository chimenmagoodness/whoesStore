from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0029_store_search_placement'),
    ]

    operations = [
        migrations.AlterField(
            model_name='advertisingplacement',
            name='slug',
            field=models.SlugField(
                help_text='Display locations: homepage, product_discovery, product_search, store_search, recommended_products, store_discovery, storefront.',
                max_length=50,
                unique=True,
            ),
        ),
    ]