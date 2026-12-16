from django.db import migrations, models


def approve_legacy_reviews(apps, schema_editor):
    Review = apps.get_model('products', 'Review')
    Review.objects.all().update(is_approved=True)


class Migration(migrations.Migration):
    dependencies = [('products', '0004_coupon_couponusage_testimonial_order_discount_amount_and_more')]

    operations = [
        migrations.AddField(
            model_name='review',
            name='is_reported',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(approve_legacy_reviews, migrations.RunPython.noop),
    ]
