import logging
import urllib.error
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accounts.entitlements import current_period_end
from accounts.models import notify_user
from .models import (
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
)

logger = logging.getLogger(__name__)


def _minor_units(amount, currency):
    multiplier = Decimal('1') if currency.upper() in {'JPY', 'KRW'} else Decimal('100')
    return int((Decimal(amount) * multiplier).quantize(Decimal('1')))


def create_subscription_invoice(subscription, payment=None, *, status='open'):
    return SubscriptionInvoice.objects.create(
        invoice_number=f'LH-SUB-{timezone.now():%Y%m%d}-{uuid4().hex[:8].upper()}',
        seller=subscription.seller,
        subscription=subscription,
        payment=payment,
        amount=payment.amount if payment else subscription.price,
        currency=subscription.currency,
        status=status,
        billing_period_start=subscription.current_period_start,
        billing_period_end=subscription.current_period_end,
        due_at=subscription.current_period_end,
        line_items=[{
            'description': f'{subscription.plan.name} ({subscription.get_billing_interval_display()})',
            'amount': str(payment.amount if payment else subscription.price),
            'currency': subscription.currency,
        }],
    )


@transaction.atomic
def activate_subscription_payment(payment, verified):
    payment = SubscriptionPayment.objects.select_for_update().select_related(
        'subscription', 'subscription__plan', 'seller__user',
    ).get(pk=payment.pk)
    if payment.status == 'success':
        return payment

    subscription = Subscription.objects.select_for_update().get(pk=payment.subscription_id)
    expected_amount = _minor_units(payment.amount, payment.currency)
    try:
        verified_amount = int(verified.get('amount') or 0)
    except (TypeError, ValueError):
        return None
    if (
        verified.get('status') != 'success'
        or str(verified.get('reference')) != payment.reference
        or verified_amount != expected_amount
        or (verified.get('currency') or '').upper() != payment.currency
    ):
        return None

    now = timezone.now()
    previous_status = subscription.status
    period_start = now
    if (
        payment.provider_metadata.get('manual_renewal')
        and subscription.current_period_end
        and subscription.current_period_end > now
    ):
        period_start = max(now, subscription.current_period_end)
    period_end = current_period_end(period_start, subscription.billing_interval)
    provider_subscription = verified.get('subscription') or {}
    provider_subscription = provider_subscription if isinstance(provider_subscription, dict) else {}
    authorization = verified.get('authorization') or {}
    authorization = authorization if isinstance(authorization, dict) else {}
    provider_subscription_reference = (
        provider_subscription.get('subscription_code')
        or subscription.provider_subscription_reference
    )
    previous_live_subscriptions = Subscription.objects.select_for_update().filter(
        seller=subscription.seller,
        status__in=Subscription.LIVE_STATUSES,
    ).exclude(pk=subscription.pk)
    for previous in previous_live_subscriptions:
        old_status = previous.status
        previous.status = 'canceled'
        previous.cancel_at_period_end = False
        previous.canceled_at = now
        previous.save(update_fields=['status', 'cancel_at_period_end', 'canceled_at', 'updated_at'])
        SubscriptionEvent.objects.create(
            subscription=previous,
            event_type='replaced',
            previous_state=old_status,
            new_state='canceled',
            source='payment',
            metadata={'replacement_subscription_id': subscription.pk},
        )

    subscription.status = 'active'
    subscription.starts_at = subscription.starts_at or now
    subscription.current_period_start = period_start
    subscription.current_period_end = period_end
    subscription.grace_period_ends_at = None
    subscription.next_billing_at = period_end
    subscription.last_successful_payment_at = now
    subscription.automatic_renewal = bool(
        provider_subscription_reference
        and (
            authorization.get('reusable')
            or subscription.automatic_renewal
            or payment.provider_metadata.get('legacy_profile_checkout')
        )
    )
    subscription.provider_subscription_reference = (
        provider_subscription_reference if subscription.automatic_renewal else ''
    )
    subscription.save()

    payment.status = 'success'
    payment.provider_reference = str(verified.get('id') or '')
    payment.payment_method = verified.get('channel') or payment.payment_method
    payment.paid_at = now
    payment.plan_name_snapshot = payment.plan_name_snapshot or subscription.plan.name
    payment.billing_interval_snapshot = payment.billing_interval_snapshot or subscription.billing_interval
    payment.commission_percent_snapshot = payment.commission_percent_snapshot or subscription.commission_percent
    payment.provider_metadata = {
        'channel': verified.get('channel', ''),
        'gateway_response': verified.get('gateway_response', ''),
        'authorization_reusable': bool(authorization.get('reusable')),
    }
    payment.save(update_fields=[
        'status', 'provider_reference', 'payment_method', 'paid_at', 'provider_metadata',
        'plan_name_snapshot', 'billing_interval_snapshot', 'commission_percent_snapshot',
    ])
    profile = subscription.seller
    from .models import FinancialLedgerEntry
    FinancialLedgerEntry.objects.get_or_create(
        reference=f'{payment.reference}:subscription-revenue',
        defaults={
            'seller': profile,
            'subscription_payment': payment,
            'kind': 'subscription',
            'amount': payment.amount,
            'currency': payment.currency,
            'description': f'{subscription.plan.name} subscription payment',
            'metadata': {
                'plan_name': payment.plan_name_snapshot or subscription.plan.name,
                'billing_interval': payment.billing_interval_snapshot or subscription.billing_interval,
                'commission_percent': str(payment.commission_percent_snapshot or subscription.commission_percent),
            },
        },
    )
    SubscriptionInvoice.objects.filter(payment=payment).update(
        status='paid',
        paid_at=now,
        billing_period_start=period_start,
        billing_period_end=period_end,
    )
    invoice = SubscriptionInvoice.objects.filter(payment=payment).first()
    if invoice is None:
        invoice = create_subscription_invoice(subscription, payment, status='paid')
        invoice.paid_at = now
        invoice.billing_period_start = period_start
        invoice.billing_period_end = period_end
        invoice.save(update_fields=[
            'paid_at', 'billing_period_start', 'billing_period_end',
        ])

    profile.subscription_status = 'active'
    profile.is_premium = True
    profile.paystack_billing_period = 'yearly' if subscription.billing_interval == 'annual' else 'monthly'
    profile.paystack_plan_code = (
        profile.paystack_plan_code if subscription.automatic_renewal else ''
    )
    profile.paystack_expected_amount = expected_amount
    profile.paystack_reference = payment.reference
    customer = verified.get('customer') or {}
    if isinstance(customer, dict) and customer.get('customer_code'):
        profile.paystack_customer_code = customer['customer_code']
    profile.paystack_subscription_code = subscription.provider_subscription_reference
    email_token = (
        provider_subscription.get('email_token')
        or verified.get('email_token')
        or profile.paystack_email_token
    )
    profile.paystack_email_token = email_token if subscription.automatic_renewal else ''
    profile.paystack_renewal_at = period_end
    profile.save(update_fields=[
        'subscription_status', 'is_premium', 'paystack_billing_period',
        'paystack_plan_code', 'paystack_expected_amount', 'paystack_reference',
        'paystack_customer_code', 'paystack_subscription_code', 'paystack_renewal_at',
        'paystack_email_token', 'updated_at',
    ])
    SubscriptionEvent.objects.create(
        subscription=subscription,
        event_type='payment_succeeded',
        previous_state=previous_status,
        new_state='active',
        source='paystack',
        metadata={'payment_reference': payment.reference},
    )

    notify_user(
        profile.user,
        f'{subscription.plan.name} plan activated',
        f'Your {subscription.get_billing_interval_display().lower()} subscription is active through {period_end:%Y-%m-%d}.\n\nView your invoice: {settings.SITE_URL.rstrip("/")}{reverse("subscription_invoice", args=[invoice.pk])}\nView your payment receipt: {settings.SITE_URL.rstrip("/")}{reverse("subscription_receipt", args=[invoice.pk])}',
        target_url='/subscriptions/',
        kind='payment_success',
        email=True,
    )
    return payment


def _subscription_event_exists(subscription, event_type, period_end):
    period_end_value = period_end.isoformat()
    return any(
        event.metadata.get('period_end') == period_end_value
        for event in subscription.events.filter(event_type=event_type).only('metadata')
    )


def _send_renewal_notice(subscription, event_type, title, body, period_end):
    if _subscription_event_exists(subscription, event_type, period_end):
        return False
    subscription_url = f'{settings.SITE_URL.rstrip("/")}/subscriptions/'
    notify_user(
        subscription.seller.user,
        title,
        f'{body}\n\nManage your subscription: {subscription_url}',
        target_url='/subscriptions/',
        kind='billing',
        email=True,
    )
    SubscriptionEvent.objects.create(
        subscription=subscription,
        event_type=event_type,
        previous_state=subscription.status,
        new_state=subscription.status,
        source='system',
        metadata={'period_end': period_end.isoformat()},
    )
    return True


def _maintain_subscription(subscription_id, now):
    grace_days = max(0, int(settings.SUBSCRIPTION_DEFAULT_GRACE_DAYS))
    with transaction.atomic():
        subscription = Subscription.objects.select_for_update().select_related(
            'seller__user', 'plan',
        ).get(pk=subscription_id)
        if not subscription.current_period_end:
            return {'reminders': 0, 'grace_started': 0, 'expired': 0}

        period_end = subscription.current_period_end
        result = {'reminders': 0, 'grace_started': 0, 'expired': 0}
        if subscription.status in {
            'active', 'trialing', 'past_due', 'cancel_at_period_end',
        } and period_end > now:
            time_left = period_end - now
            if time_left <= timedelta(days=7):
                if not SubscriptionInvoice.objects.filter(
                    subscription=subscription,
                    billing_period_end=period_end,
                    status='open',
                ).exists():
                    create_subscription_invoice(subscription)
                if time_left > timedelta(days=1):
                    sent = _send_renewal_notice(
                        subscription,
                        'renewal_reminder_7_days',
                        f'{subscription.plan.name} plan renewal reminder',
                        f'Your plan expires on {period_end:%Y-%m-%d}. Renew from your subscription dashboard to keep your paid features.',
                        period_end,
                    )
                    result['reminders'] += int(sent)
                else:
                    sent = _send_renewal_notice(
                        subscription,
                        'renewal_reminder_1_day',
                        f'{subscription.plan.name} plan expires soon',
                        f'Your plan expires on {period_end:%Y-%m-%d}. Renew now to avoid interruption to your paid features.',
                        period_end,
                    )
                    result['reminders'] += int(sent)

        if period_end <= now and subscription.status != 'grace_period':
            previous_status = subscription.status
            subscription.status = 'grace_period'
            subscription.grace_period_ends_at = period_end + timedelta(days=grace_days)
            subscription.save(update_fields=[
                'status', 'grace_period_ends_at', 'updated_at',
            ])
            subscription.seller.subscription_status = 'grace_period'
            subscription.seller.is_premium = True
            subscription.seller.save(update_fields=[
                'subscription_status', 'is_premium', 'updated_at',
            ])
            SubscriptionEvent.objects.create(
                subscription=subscription,
                event_type='grace_period_started',
                previous_state=previous_status,
                new_state='grace_period',
                source='system',
                metadata={
                    'period_end': period_end.isoformat(),
                    'grace_period_ends_at': subscription.grace_period_ends_at.isoformat(),
                },
            )
            notify_user(
                subscription.seller.user,
                f'{subscription.plan.name} plan is in its grace period',
                f'Your plan expired on {period_end:%Y-%m-%d}. Renew by {subscription.grace_period_ends_at:%Y-%m-%d} to keep your paid features.\n\nManage your subscription: {settings.SITE_URL.rstrip("/")}/subscriptions/',
                target_url='/subscriptions/',
                kind='billing',
                email=True,
            )
            result['grace_started'] = 1

        if subscription.status == 'grace_period':
            if not subscription.grace_period_ends_at:
                subscription.grace_period_ends_at = period_end + timedelta(days=grace_days)
                subscription.save(update_fields=['grace_period_ends_at', 'updated_at'])
            if subscription.grace_period_ends_at <= now:
                previous_status = subscription.status
                subscription.status = 'expired'
                subscription.canceled_at = now
                subscription.save(update_fields=[
                    'status', 'canceled_at', 'updated_at',
                ])
                SubscriptionEvent.objects.create(
                    subscription=subscription,
                    event_type='expired',
                    previous_state=previous_status,
                    new_state='expired',
                    source='system',
                    metadata={
                        'period_end': period_end.isoformat(),
                        'grace_period_ends_at': subscription.grace_period_ends_at.isoformat(),
                    },
                )
                from accounts.entitlements import current_subscription
                if current_subscription(subscription.seller) is None:
                    subscription.seller.subscription_status = 'expired'
                    subscription.seller.is_premium = False
                    subscription.seller.save(update_fields=[
                        'subscription_status', 'is_premium', 'updated_at',
                    ])
                notify_user(
                    subscription.seller.user,
                    f'{subscription.plan.name} plan expired',
                    f'Your subscription grace period ended. Your account is now on the free plan. Choose a plan to restore paid features.\n\nChoose a plan: {settings.SITE_URL.rstrip("/")}/subscriptions/',
                    target_url='/subscriptions/',
                    kind='billing',
                    email=True,
                )
                result['expired'] = 1
    return result


def _disable_legacy_renewal(subscription_id):
    subscription = Subscription.objects.select_related('seller__user').get(pk=subscription_id)
    if (
        not subscription.automatic_renewal
        or subscription.cancel_at_period_end
        or subscription.status not in Subscription.LIVE_STATUSES
    ):
        return False
    profile = subscription.seller
    if (
        not settings.PAYSTACK_SECRET_KEY
        or not profile.paystack_email_token
        or not subscription.provider_subscription_reference
    ):
        logger.error(
            'Cannot disable legacy Paystack renewal for subscription %s: billing credentials are missing.',
            subscription_id,
        )
        return True

    try:
        from .views import _paystack_request
        _paystack_request('/subscription/disable', method='POST', payload={
            'code': subscription.provider_subscription_reference,
            'token': profile.paystack_email_token,
        })
    except (urllib.error.URLError, TimeoutError, ValueError):
        logger.exception('Could not disable legacy Paystack renewal for subscription %s', subscription_id)
        return True

    with transaction.atomic():
        subscription = Subscription.objects.select_for_update().get(pk=subscription_id)
        if not subscription.automatic_renewal:
            return False
        previous_status = subscription.status
        subscription.automatic_renewal = False
        if subscription.status in {'active', 'trialing', 'past_due'}:
            subscription.status = 'cancel_at_period_end'
            subscription.cancel_at_period_end = True
        subscription.save(update_fields=[
            'automatic_renewal', 'status', 'cancel_at_period_end', 'updated_at',
        ])
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event_type='legacy_renewal_disabled',
            previous_state=previous_status,
            new_state=subscription.status,
            source='system',
        )
        profile.subscription_status = subscription.status
        profile.save(update_fields=['subscription_status', 'updated_at'])
    try:
        period_end_text = (
            subscription.current_period_end.strftime('%Y-%m-%d')
            if subscription.current_period_end
            else 'the end of your current billing period'
        )
        notify_user(
            profile.user,
            'Subscription renewal is now manual',
            f'Paystack automatic renewal was disabled. Your paid features remain available through {period_end_text}. Renew manually from your subscription dashboard.',
            target_url='/subscriptions/',
            kind='billing',
            email=True,
        )
    except Exception:
        logger.exception('Could not notify seller about manual renewal for subscription %s', subscription_id)
        return True
    return False


def process_subscription_maintenance(*, now=None):
    now = now or timezone.now()
    subscription_ids = Subscription.objects.filter(
        status__in=[
            'active', 'trialing', 'past_due', 'cancel_at_period_end',
            'grace_period',
        ],
        current_period_end__isnull=False,
    ).values_list('pk', flat=True)
    totals = {'processed': 0, 'reminders': 0, 'grace_started': 0, 'expired': 0, 'errors': 0}
    for subscription_id in subscription_ids.iterator():
        try:
            totals['errors'] += int(_disable_legacy_renewal(subscription_id))
            result = _maintain_subscription(subscription_id, now)
        except Exception:
            logger.exception('Subscription maintenance failed for subscription %s', subscription_id)
            totals['errors'] += 1
            continue
        totals['processed'] += 1
        for key in ('reminders', 'grace_started', 'expired'):
            totals[key] += result[key]
    return totals
