from django.db import migrations


def backfill_order_buyer(apps, schema_editor):
    Order = apps.get_model('products', 'Order')
    User = apps.get_model('auth', 'User')
    users_by_email = {}
    for user in User.objects.exclude(email='').values('id', 'email'):
        key = user['email'].strip().casefold()
        if key:
            users_by_email.setdefault(key, []).append(user['id'])
    for order in Order.objects.filter(buyer__isnull=True).exclude(buyer_email='').iterator():
        matches = users_by_email.get(order.buyer_email.strip().casefold(), [])
        if len(matches) == 1:
            order.buyer_id = matches[0]
            order.save(update_fields=['buyer'])


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0027_repair_home_testimonial_selection_and_option_kind'),
    ]

    operations = [
        migrations.RunPython(backfill_order_buyer, migrations.RunPython.noop),
    ]
