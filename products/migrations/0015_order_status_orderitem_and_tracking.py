from django.db import migrations, models
import django.db.models.deletion


STATUS_CHOICES = [
    ('pending', 'Order placed'),
    ('paid', 'Payment confirmed'),
    ('processing', 'Preparing your order'),
    ('shipped', 'Shipped'),
    ('out_for_delivery', 'Out for delivery'),
    ('delivered', 'Delivered'),
    ('cancelled', 'Cancelled'),
]


def backfill_order_data(apps, schema_editor):
    Order = apps.get_model('products', 'Order')
    OrderItem = apps.get_model('products', 'OrderItem')
    database = schema_editor.connection.alias

    for order in Order.objects.using(database).select_related('product').iterator():
        if order.is_paid:
            if order.product.product_type == 'physical':
                status = {
                    'processing': 'processing',
                    'shipped': 'shipped',
                    'out_for_delivery': 'out_for_delivery',
                    'delivered': 'delivered',
                }.get(order.fulfillment_status, 'paid')
            else:
                status = 'paid'
        else:
            status = 'pending'

        Order.objects.using(database).filter(pk=order.pk).update(
            status=status,
            carrier=order.tracking_carrier,
        )
        OrderItem.objects.using(database).get_or_create(
            order_id=order.pk,
            product_id=order.product_id,
            defaults={
                'quantity': 1,
                'unit_price': order.product.price,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0014_alter_product_category'),
    ]

    operations = [
        migrations.AddField(
            model_name='order',
            name='status',
            field=models.CharField(choices=STATUS_CHOICES, default='pending', max_length=20),
        ),
        migrations.AddField(
            model_name='order',
            name='paid_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='order',
            name='shipped_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='order',
            name='delivered_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='order',
            name='carrier',
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name='order',
            name='tracking_url',
            field=models.URLField(blank=True),
        ),
        migrations.AlterField(
            model_name='order',
            name='fulfillment_status',
            field=models.CharField(
                choices=[
                    ('unfulfilled', 'Unfulfilled'),
                    ('processing', 'Processing'),
                    ('shipped', 'Shipped'),
                    ('out_for_delivery', 'Out for delivery'),
                    ('delivered', 'Delivered'),
                ],
                default='unfulfilled',
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='order',
            name='tracking_number',
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.CreateModel(
            name='OrderItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('color', models.CharField(blank=True, max_length=60)),
                ('size', models.CharField(blank=True, max_length=60)),
                ('quantity', models.PositiveIntegerField(default=1)),
                ('unit_price', models.DecimalField(decimal_places=2, max_digits=12)),
                ('order', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='products.order')),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='order_items', to='products.product')),
            ],
            options={
                'ordering': ['pk'],
                'constraints': [
                    models.CheckConstraint(condition=models.Q(('quantity__gte', 1)), name='order_item_quantity_positive'),
                ],
            },
        ),
        migrations.RunPython(backfill_order_data, migrations.RunPython.noop),
    ]
