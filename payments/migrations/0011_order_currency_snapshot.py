from django.db import migrations


def snapshot_order_currencies(apps, schema_editor):
    alias = schema_editor.connection.alias
    Order = apps.get_model('products', 'Order')
    PaystackPayment = apps.get_model('payments', 'PaystackPayment')

    for order in Order.objects.using(alias).filter(currency='').select_related('product').iterator():
        order.currency = order.product.currency or 'USD'
        order.save(update_fields=['currency'], using=alias)

    for payment in PaystackPayment.objects.using(alias).select_related('order').iterator():
        if payment.currency:
            Order.objects.using(alias).filter(pk=payment.order_id).update(currency=payment.currency.upper())


class Migration(migrations.Migration):
    dependencies = [
        ('payments', '0010_seed_plan_link_limits'),
        ('products', '0008_coupon_currency_order_currency_product_currency'),
    ]

    operations = [
        migrations.RunPython(snapshot_order_currencies, migrations.RunPython.noop),
    ]
