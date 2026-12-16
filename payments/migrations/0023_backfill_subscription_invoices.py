from django.db import migrations


def create_missing_paid_invoices(apps, schema_editor):
    SubscriptionInvoice = apps.get_model('payments', 'SubscriptionInvoice')
    SubscriptionPayment = apps.get_model('payments', 'SubscriptionPayment')
    database = schema_editor.connection.alias

    payments = SubscriptionPayment.objects.using(database).filter(
        status='success',
    ).exclude(
        invoice__isnull=False,
    ).select_related('subscription__plan')
    for payment in payments.iterator():
        subscription = payment.subscription
        billing_interval = payment.billing_interval_snapshot or subscription.billing_interval
        plan_name = payment.plan_name_snapshot or subscription.plan.name
        issued_at = payment.paid_at or payment.created_at
        invoice_number = f'LH-SUB-{issued_at:%Y%m%d}-{payment.pk:08d}'
        invoice = SubscriptionInvoice.objects.using(database).create(
            invoice_number=invoice_number,
            seller_id=payment.seller_id,
            subscription_id=payment.subscription_id,
            payment_id=payment.pk,
            amount=payment.amount,
            currency=payment.currency,
            status='paid',
            billing_period_start=payment.billing_period_start,
            billing_period_end=payment.billing_period_end,
            paid_at=payment.paid_at or issued_at,
            line_items=[{
                'description': f'{plan_name} ({billing_interval})',
                'amount': str(payment.amount),
                'currency': payment.currency,
            }],
        )
        SubscriptionInvoice.objects.using(database).filter(pk=invoice.pk).update(
            issued_at=issued_at,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0022_subscription_grace_period_ends_at'),
    ]

    operations = [
        migrations.RunPython(create_missing_paid_invoices, migrations.RunPython.noop),
    ]
