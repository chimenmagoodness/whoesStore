import stripe
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from accounts.models import UserProfile
from accounts.entitlements import current_period_end
from accounts.access import seller_required
from products.models import Product, ProductOption, Order, OrderItem
from products.order_utils import create_order_with_items, parse_lines
from .models import (
    CommissionException,
    CommissionSettings,
    FinancialLedgerEntry,
    PaystackPayment,
    StripePayment,
    PaystackWebhookEvent,
    SellerPayout,
    SellerPayoutAccount,
    SubscriptionBillingEvent,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
    SubscriptionPlan,
)
from .paystack import paystack_request as _paystack_request

PAYSTACK_API_URL = getattr(settings, 'PAYSTACK_BASE_URL', 'https://api.paystack.co').rstrip('/')
logger = logging.getLogger(__name__)


def _minor_units(amount, currency):
    zero_decimal = {'JPY', 'KRW'}
    return int((Decimal(amount) * (Decimal('1') if currency.upper() in zero_decimal else Decimal('100'))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def calculate_marketplace_shares(gross, percent, fixed=Decimal('0.00')):
    gross = Decimal(gross).quantize(Decimal('0.01'))
    commission = (gross * Decimal(percent) / Decimal('100')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    commission = min(gross, commission + Decimal(fixed).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    return min(gross, commission), max(Decimal('0.00'), gross - commission)


@require_POST
@login_required
def paystack_product_initialize_view(request, pk):
    product = get_object_or_404(Product, pk=pk, is_active=True, profile__store_visible=True)
    if product.is_physical() and product.inventory_count is not None and product.inventory_count < 1:
        messages.error(request, 'This product is currently out of stock.')
        return redirect('product_detail', pk=pk)
    form = CheckoutForm(request.POST, is_physical=product.is_physical())
    if request.method != 'POST' or not form.is_valid():
        messages.error(request, 'Complete the required checkout details first.')
        return redirect('product_detail', pk=pk)
    try:
        lines = parse_lines(request, product)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('product_detail', pk=pk)
    currency = product.currency.upper()
    commission_settings = CommissionSettings.current()
    product_amount = sum(
        (product.price * quantity for _color, _size, quantity in lines),
        Decimal('0.00'),
    ) + (product.shipping_fee if product.is_physical() else Decimal('0.00'))
    coupon = None
    usd_discount = Decimal('0.00')
    coupon_code = request.POST.get('coupon_code', '').strip().upper()
    if coupon_code:
        from accounts.entitlements import can_use_feature
        if not can_use_feature(product.profile, 'discount_coupons'):
            messages.error(request, 'Discount coupons are available on a paid creator plan.')
            return redirect('product_detail', pk=pk)
        from products.models import Coupon
        coupon = Coupon.objects.filter(profile=product.profile, code=coupon_code).first()
        product_discount = coupon.calculate_discount(product, product_amount) if coupon else None
        if product_discount is None:
            messages.error(request, 'That coupon is invalid or is not available for this product.')
            return redirect('product_detail', pk=pk)
    else:
        product_discount = Decimal('0.00')
    amount = product_amount - product_discount
    discount = product_discount
    if amount < 0:
        messages.error(request, 'The coupon produced an invalid order total.')
        return redirect('product_detail', pk=pk)
    if amount == 0:
        if not product.is_in_stock():
            messages.error(request, 'This product is currently out of stock.')
            return redirect('product_detail', pk=pk)
        order = create_order_with_items(
            product,
            lines,
            buyer=request.user,
            buyer_name=form.cleaned_data['buyer_name'],
            buyer_email=request.user.email or form.cleaned_data['buyer_email'],
            amount_paid=Decimal('0.00'),
            currency=currency,
            coupon=coupon,
            discount_amount=discount,
            shipping_address=form.cleaned_data.get('shipping_address', ''),
            shipping_city=form.cleaned_data.get('shipping_city', ''),
            shipping_state=form.cleaned_data.get('shipping_state', ''),
            shipping_zip=form.cleaned_data.get('shipping_zip', ''),
            shipping_country=form.cleaned_data.get('shipping_country', 'NG'),
            fulfillment_status='unfulfilled' if product.is_physical() else 'processing',
        )
        from .views import _confirm_paid_order
        order = _confirm_paid_order(order)
        if not order.is_paid:
            messages.error(request, 'This coupon just reached its usage limit. Please try another coupon.')
            return redirect('product_detail', pk=pk)
        return redirect('buyer_order_detail', token=order.download_token)
    if not settings.PAYSTACK_SECRET_KEY:
        messages.error(request, 'Paystack checkout is not configured. Set PAYSTACK_SECRET_KEY in your .env file with real keys from your Paystack dashboard (https://dashboard.paystack.com/#/settings/developer).')
        return redirect('product_detail', pk=pk)
    if currency not in {c.strip().upper() for c in commission_settings.supported_currencies.split(',') if c.strip()}:
        messages.error(request, 'Paystack checkout is not enabled for this store currency. Set PAYSTACK_SECRET_KEY and ensure the currency is supported in your Paystack dashboard.')
        return redirect('product_detail', pk=pk)
    payout_account = getattr(product.profile, 'payout_account', None)
    if (
        not payout_account
        or not payout_account.payment_ready
        or payout_account.currency != currency
    ):
        messages.error(request, 'This seller has not completed Paystack setup for the product currency yet.')
        return redirect('product_detail', pk=pk)
    if not product.is_in_stock():
        messages.error(request, 'This product is currently out of stock.')
        return redirect('product_detail', pk=pk)
    order = create_order_with_items(
        product,
        lines,
        buyer=request.user,
        buyer_name=form.cleaned_data['buyer_name'],
        buyer_email=request.user.email or form.cleaned_data['buyer_email'],
        amount_paid=amount, currency=currency, coupon=coupon, discount_amount=discount, shipping_address=form.cleaned_data.get('shipping_address', ''),
        shipping_city=form.cleaned_data.get('shipping_city', ''), shipping_state=form.cleaned_data.get('shipping_state', ''),
        shipping_zip=form.cleaned_data.get('shipping_zip', ''), shipping_country=form.cleaned_data.get('shipping_country', 'NG'),
        fulfillment_status='unfulfilled' if product.is_physical() else 'processing',
    )
    from .commission import resolve_commission
    commission_snapshot = resolve_commission(product, currency, order.shipping_country)
    percent = commission_snapshot['percent']
    commission, seller_share = calculate_marketplace_shares(amount, percent, commission_snapshot['fixed'])
    if commission != Decimal(_minor_units(commission, currency)) / (Decimal('1') if currency in {'JPY', 'KRW'} else Decimal('100')):
        messages.error(request, 'This commission cannot be represented in the selected currency minor unit.')
        order.delete()
        return redirect('product_detail', pk=pk)
    reference = f'lh-order-{order.pk}-{uuid4().hex}'
    payment = PaystackPayment.objects.create(
        order=order,
        reference=reference,
        currency=currency,
        gross_amount=amount,
        commission_percent_snapshot=percent,
        commission_fixed_snapshot=commission_snapshot['fixed'],
        commission_rule_snapshot=commission_snapshot['rule_id'],
        seller_plan_snapshot=commission_snapshot['plan_name'],
        platform_commission=commission,
        seller_amount=seller_share,
    )
    try:
        fee_allocation = commission_settings.payment_fee_allocation
        payment.fee_allocation = fee_allocation
        payment.save(update_fields=['fee_allocation', 'updated_at'])
        payload = {'email': order.buyer_email, 'amount': _minor_units(amount, currency), 'currency': currency,
                   'reference': reference, 'callback_url': settings.SITE_URL + reverse('paystack_product_callback'),
                   'metadata': {'order_id': order.pk, 'product_id': product.pk, 'purpose': 'product_purchase'},
                   'subaccount': payout_account.subaccount_code,
                   'transaction_charge': _minor_units(commission, currency),
                   'bearer': 'account' if fee_allocation == 'platform' else 'subaccount'}

        result = _paystack_request('/transaction/initialize', method='POST', payload=payload)
        response = redirect(result['authorization_url'])
        response.status_code = 303
        return response
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
        logger.warning('Paystack initialization failed for payment %s: %s', reference, exc)
        payment.status = 'failed'
        payment.failure_reason = 'Paystack transaction initialization failed.'
        payment.save(update_fields=['status', 'failure_reason', 'updated_at'])
        messages.error(request, 'Unable to start Paystack checkout. Please try again.')
        return redirect('product_detail', pk=pk)


@transaction.atomic
def _confirm_paystack_product_payment(reference, verified):
    payment = PaystackPayment.objects.select_for_update().select_related('order', 'order__product', 'order__product__profile').filter(reference=reference).first()
    if not payment or payment.status == 'success':
        return payment
    if payment.status not in {'initialized', 'abandoned'}:
        return None
    order = payment.order
    expected_amount = _minor_units(payment.gross_amount, payment.currency)
    if (verified.get('status') != 'success' or verified.get('reference') != payment.reference
            or int(verified.get('amount') or 0) != expected_amount or verified.get('currency') != payment.currency):
        return None
    if order.coupon_id:
        from products.models import Coupon
        coupon = Coupon.objects.filter(pk=order.coupon_id).first()
        if not coupon or (coupon.max_uses is not None and coupon.usage_count >= coupon.max_uses):
            return None
    locked_order = Order.objects.select_for_update().get(pk=order.pk)
    if not locked_order.is_paid:
        payment.gateway_transaction_id = str(verified.get('id', ''))
        payment.processing_fee = Decimal(verified.get('fees') or 0) / Decimal(
            '1' if payment.currency in {'JPY', 'KRW'} else '100'
        )
        if payment.fee_allocation == 'seller':
            payment.seller_amount = max(Decimal('0.00'), payment.seller_amount - payment.processing_fee)
        payment.paid_at = timezone.now()
        confirmed_order = _confirm_paid_order(locked_order)
        if not confirmed_order.is_paid:
            payment.status = 'disputed'
            payment.failure_reason = 'Payment verified but order fulfillment needs administrator review.'
            payment.save(update_fields=[
                'status', 'gateway_transaction_id', 'processing_fee', 'paid_at',
                'failure_reason', 'updated_at',
            ])
            logger.error('Verified Paystack payment %s could not fulfill order %s', reference, order.pk)
            from accounts.models import notify_user
            notify_user(
                order.product.profile.user,
                f'Payment needs review for {order.product.title}',
                f'Paystack verified order #{order.pk}, but it could not be fulfilled automatically.',
                target_url='/platform-admin/',
                kind='payment_success',
                email=True,
            )
            return payment
    payment.status = 'success'
    payment.failure_reason = ''
    payment.save(update_fields=[
        'status', 'gateway_transaction_id', 'processing_fee', 'paid_at',
        'failure_reason', 'updated_at',
    ])
    ledger_entries = [
        ('gross_sale', payment.gross_amount),
        ('sale', payment.seller_amount),
        ('commission', payment.platform_commission),
    ]
    for kind, amount in ledger_entries:
        FinancialLedgerEntry.objects.get_or_create(payment=payment, kind=kind, defaults={
            'seller': order.product.profile, 'amount': amount, 'currency': payment.currency,
            'reference': f'{payment.reference}:{kind}', 'description': f'Order #{order.pk}',
        })
    if payment.processing_fee and payment.fee_allocation == 'platform':
        FinancialLedgerEntry.objects.get_or_create(payment=payment, kind='fee', defaults={
            'seller': order.product.profile,
            'amount': payment.processing_fee,
            'currency': payment.currency,
            'reference': f'{payment.reference}:fee',
            'description': f'Paystack processing fee for order #{order.pk}',
        })
    from accounts.models import notify_user
    notify_user(
        order.product.profile.user,
        f'Payment received for {order.product.title}',
        f'Order #{order.pk} was paid. Seller share: {payment.currency} {payment.seller_amount}.',
        target_url='/dashboard/sales/',
        kind='payment_success',
        email=True,
    )
    return payment


@csrf_exempt
@require_POST
def paystack_product_webhook_view(request):
    secret = settings.PAYSTACK_WEBHOOK_SECRET or settings.PAYSTACK_SECRET_KEY
    signature = request.headers.get('x-paystack-signature', '')
    expected = hmac.new(secret.encode(), request.body, hashlib.sha512).hexdigest() if secret else ''
    if not expected or not hmac.compare_digest(signature, expected):
        return HttpResponse(status=400)
    try:
        event = json.loads(request.body)
        event_type, data = event.get('event', ''), event.get('data') or {}
    except (ValueError, UnicodeDecodeError):
        return HttpResponseBadRequest()
    reference = data.get('reference', '')
    event_id = f"{event_type}:{reference}:{data.get('id', data.get('transaction', ''))}"
    safe_payload = {
        'event': event_type,
        'data': {
            key: data.get(key)
            for key in ('id', 'reference', 'status', 'amount', 'currency', 'fees', 'transaction', 'refund', 'gateway_response')
            if data.get(key) is not None
        },
    }
    with transaction.atomic():
        record, created = PaystackWebhookEvent.objects.get_or_create(
            event_id=event_id,
            defaults={'event_type': event_type, 'payload': safe_payload},
        )
        if not created and record.processed:
            return HttpResponse(status=200)
        record.attempts += 1
        if event_type == 'charge.success' and reference:
            try:
                verified = _paystack_request(f'/transaction/verify/{reference}')
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                record.processing_error = 'Paystack transaction verification failed.'
                record.save(update_fields=['attempts', 'processing_error'])
                logger.warning('Could not verify Paystack webhook %s: %s', event_id, exc)
                return HttpResponse(status=503)
            with transaction.atomic():
                from .ad_views import confirm_ad_balance_deposit, confirm_ad_payment
                payment = confirm_ad_payment(reference, verified)
                if payment is None:
                    payment = confirm_ad_balance_deposit(reference, verified)
                if payment is None:
                    payment = _confirm_paystack_product_payment(reference, verified)
            if payment is None:
                record.processing_error = 'Verified payment could not be matched or fulfilled.'
                record.save(update_fields=['attempts', 'processing_error'])
                return HttpResponse(status=400)
        elif event_type in {'charge.failed', 'charge.abandoned'} and reference:
            from .models import AdvertisingPayment
            AdvertisingPayment.objects.filter(reference=reference, status='initialized').update(status='failed')
            from .models import SellerAdBalanceEntry
            SellerAdBalanceEntry.objects.filter(reference=reference, status='pending').update(status='failed')
            PaystackPayment.objects.filter(reference=reference, status='initialized').update(
                status='failed' if event_type == 'charge.failed' else 'abandoned',
                failure_reason='Paystack reported a failed transaction.' if event_type == 'charge.failed' else 'Buyer did not complete Paystack checkout.',
            )
        elif event_type == 'chargeback.create' and reference:
            payment = PaystackPayment.objects.select_for_update().filter(reference=reference).first()
            if payment:
                amount_minor = int(data.get('amount') or 0)
                amount = Decimal(amount_minor) / Decimal(
                    '1' if payment.currency in {'JPY', 'KRW'} else '100'
                )
                dispute_ref = f'{payment.reference}:chargeback:{data.get("id", "dispute")}'
                FinancialLedgerEntry.objects.get_or_create(
                    reference=dispute_ref,
                    defaults={
                        'seller': payment.order.product.profile,
                        'payment': payment,
                        'kind': 'chargeback',
                        'amount': -amount,
                        'currency': payment.currency,
                        'description': f'Paystack chargeback for order #{payment.order_id}',
                    },
                )
                payment.status = 'disputed'
                payment.save(update_fields=['status', 'updated_at'])
        elif event_type == 'refund.processed':
            transaction_data = data.get('transaction') or {}
            payment_reference = transaction_data.get('reference') or reference
            payment = PaystackPayment.objects.select_for_update().filter(reference=payment_reference).first()
            if payment:
                refund_id = str(data.get('id') or reference or '')
                amount_minor = int(data.get('amount') or 0)
                amount = Decimal(amount_minor) / Decimal(
                    '1' if payment.currency in {'JPY', 'KRW'} else '100'
                )
                if amount > 0 and refund_id:
                    entry_ref = f'{payment.reference}:refund:{refund_id}'
                    _entry, entry_created = FinancialLedgerEntry.objects.get_or_create(
                        reference=entry_ref,
                        defaults={
                            'seller': payment.order.product.profile,
                            'payment': payment,
                            'kind': 'refund',
                            'amount': -amount,
                            'currency': payment.currency,
                            'description': f'Refund for order #{payment.order_id}',
                        },
                    )
                    if entry_created:
                        payment.refunded_amount += amount
                        payment.refund_reference = refund_id
                        payment.status = 'refunded' if payment.refunded_amount >= payment.gross_amount else 'partially_refunded'
                        payment.save(update_fields=[
                            'refunded_amount', 'refund_reference', 'status', 'updated_at',
                        ])
            else:
                from .models import AdvertisingPayment, AdCampaignEvent
                ad_payment = AdvertisingPayment.objects.select_for_update().select_related('campaign').filter(reference=payment_reference).first()
                if ad_payment:
                    refund_id = str(data.get('id') or reference or '')
                    amount_minor = int(data.get('amount') or 0)
                    amount = Decimal(amount_minor) / Decimal('1' if ad_payment.currency in {'JPY', 'KRW'} else '100')
                    if refund_id and amount > 0 and ad_payment.refunded_amount + amount <= ad_payment.amount:
                        _entry, entry_created = FinancialLedgerEntry.objects.get_or_create(
                            reference=f'{ad_payment.reference}:refund:{refund_id}',
                            defaults={
                                'seller': ad_payment.campaign.seller,
                                'advertising_payment': ad_payment,
                                'kind': 'refund', 'amount': -amount,
                                'currency': ad_payment.currency,
                                'description': f'Advertising campaign refund: {ad_payment.campaign.name}',
                            },
                        )
                        if entry_created:
                            ad_payment.refunded_amount += amount
                            ad_payment.refund_reference = refund_id
                            ad_payment.status = 'refunded' if ad_payment.refunded_amount >= ad_payment.amount else 'partially_refunded'
                            ad_payment.save(update_fields=['refunded_amount', 'refund_reference', 'status'])
                            previous_status = ad_payment.campaign.status
                            if ad_payment.status == 'refunded':
                                ad_payment.campaign.status = 'refunded'
                                ad_payment.campaign.save(update_fields=['status', 'updated_at'])
                            AdCampaignEvent.objects.create(
                                campaign=ad_payment.campaign, event_type='refund_processed',
                                previous_status=previous_status, new_status=ad_payment.campaign.status,
                                metadata={'refund_reference': refund_id, 'amount': str(amount)},
                            )
        elif event_type in {'charge.dispute.create', 'charge.dispute.resolve'} and reference:
            payment = PaystackPayment.objects.select_for_update().filter(reference=reference).first()
            if payment and event_type == 'charge.dispute.create':
                amount_minor = int(data.get('amount') or 0)
                amount = Decimal(amount_minor) / Decimal(
                    '1' if payment.currency in {'JPY', 'KRW'} else '100'
                )
                FinancialLedgerEntry.objects.get_or_create(
                    reference=f'{payment.reference}:chargeback:{data.get("id", "dispute")}',
                    defaults={
                        'seller': payment.order.product.profile,
                        'payment': payment,
                        'kind': 'chargeback',
                        'amount': -amount,
                        'currency': payment.currency,
                        'description': f'Paystack dispute for order #{payment.order_id}',
                    },
                )
                payment.status = 'disputed'
                payment.save(update_fields=['status', 'updated_at'])
        record.processed = True
        record.processing_error = ''
        record.processed_at = timezone.now()
        record.save(update_fields=['attempts', 'processed', 'processing_error', 'processed_at'])
    return HttpResponse(status=200)


def paystack_product_callback_view(request):
    reference = request.GET.get('reference', '')
    if not reference or not settings.PAYSTACK_SECRET_KEY:
        return HttpResponseBadRequest('Missing reference or Paystack configuration.')
    try:
        verified = _paystack_request(f'/transaction/verify/{reference}')
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Payment could not be verified yet. Your order remains pending.')
        return redirect('home')
    with transaction.atomic():
        payment = _confirm_paystack_product_payment(reference, verified)
    if payment and payment.status == 'success':
        return redirect('buyer_order_detail', token=payment.order.download_token)
    if payment:
        messages.error(request, 'Paystack did not confirm this payment. Your order remains unpaid.')
        return redirect('buyer_order_detail', token=payment.order.download_token)
    messages.error(request, 'Paystack did not confirm this payment.')
    return redirect('home')


def _activate_paystack_plan(profile, data):
    subscription = data.get('subscription') or {}
    customer = data.get('customer') or {}
    profile.subscription_status = 'active'
    profile.is_premium = True
    profile.paystack_customer_code = customer.get('customer_code', profile.paystack_customer_code)
    profile.paystack_subscription_code = subscription.get('subscription_code', profile.paystack_subscription_code)
    plan_info = subscription.get('plan') or {}
    profile.paystack_plan_code = plan_info.get('plan_code', profile.paystack_plan_code) if isinstance(plan_info, dict) else profile.paystack_plan_code
    profile.paystack_billing_period = (data.get('metadata') or {}).get('billing_period', profile.paystack_billing_period)
    profile.paystack_email_token = subscription.get('email_token') or customer.get('email_token') or profile.paystack_email_token
    next_payment_date = subscription.get('next_payment_date') or data.get('next_payment_date')
    if next_payment_date:
        from django.utils.dateparse import parse_datetime
        profile.paystack_renewal_at = parse_datetime(next_payment_date)
    profile.save(update_fields=[
        'subscription_status', 'is_premium', 'paystack_customer_code', 'paystack_subscription_code',
        'paystack_plan_code', 'paystack_billing_period', 'paystack_email_token',
        'paystack_renewal_at', 'updated_at',
    ])


def _record_subscription_payment(profile, reference, data):
    try:
        amount = int(data.get('amount') or 0)
    except (TypeError, ValueError):
        return False
    currency = (data.get('currency') or '').upper()
    if (
        not reference
        or reference != profile.paystack_reference
        or amount != profile.paystack_expected_amount
        or currency != settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
        or data.get('status') != 'success'
    ):
        return False
    plan_info = data.get('plan_object') or {}
    subscription_info = data.get('subscription') or {}
    if isinstance(subscription_info, dict):
        plan_info = plan_info or subscription_info.get('plan') or {}
    verified_plan_code = plan_info.get('plan_code') if isinstance(plan_info, dict) else None
    if verified_plan_code and verified_plan_code != profile.paystack_plan_code:
        return False
    plan = None
    if profile.paystack_plan_code:
        plan = SubscriptionPlan.objects.filter(
            Q(monthly_paystack_plan_code=profile.paystack_plan_code)
            | Q(annual_paystack_plan_code=profile.paystack_plan_code)
        ).first()
    if not plan:
        legacy_plan_codes = {
            settings.PAYSTACK_MONTHLY_PLAN_CODE,
            settings.PAYSTACK_YEARLY_PLAN_CODE,
        }
        if not profile.paystack_plan_code or profile.paystack_plan_code not in legacy_plan_codes:
            return False
        plan = SubscriptionPlan.objects.filter(slug='pro', is_active=True).first()
    if not plan:
        return False
    period = (data.get('metadata') or {}).get('billing_period') or profile.paystack_billing_period
    interval = Subscription.BILLING_ANNUAL if period in {'yearly', 'annual'} else Subscription.BILLING_MONTHLY
    currency_divisor = Decimal('1') if currency in {'JPY', 'KRW'} else Decimal('100')
    amount = (Decimal(amount) / currency_divisor).quantize(Decimal('0.01'))
    subscription_info = data.get('subscription') or {}
    subscription_code = (
        subscription_info.get('subscription_code', '')
        if isinstance(subscription_info, dict) else ''
    )
    subscription_record = Subscription.objects.filter(
        seller=profile,
        provider_subscription_reference=subscription_code,
        status__in=Subscription.LIVE_STATUSES,
    ).first() if subscription_code else None
    if not subscription_record:
        subscription_record = Subscription.objects.create(
            seller=profile,
            plan=plan,
            billing_interval=interval,
            status='pending',
            price=amount,
            currency=currency,
            commission_percent=plan.commission_percent,
            payment_provider='paystack',
        )
    payment, _ = SubscriptionPayment.objects.get_or_create(
        reference=reference,
        defaults={
            'subscription': subscription_record,
            'seller': profile,
            'amount': amount,
            'currency': currency,
            'plan_name_snapshot': plan.name,
            'billing_interval_snapshot': interval,
            'commission_percent_snapshot': plan.commission_percent,
            'status': 'pending',
            'provider_metadata': {'legacy_profile_checkout': True},
        },
    )
    invoice = SubscriptionInvoice.objects.filter(payment=payment).first()
    if not invoice:
        invoice = SubscriptionInvoice.objects.create(
            invoice_number=f'LH-SUB-{timezone.now():%Y%m%d}-{uuid4().hex[:8].upper()}',
            seller=profile,
            subscription=subscription_record,
            payment=payment,
            amount=amount,
            currency=currency,
            status='open',
            line_items=[{
                'description': f'{plan.name} ({interval})',
                'amount': str(amount),
                'currency': currency,
            }],
        )
    billed_at = timezone.now()
    paid_at_value = data.get('paid_at')
    if paid_at_value:
        from django.utils.dateparse import parse_datetime
        billed_at = parse_datetime(paid_at_value) or billed_at
    SubscriptionBillingEvent.objects.get_or_create(
        reference=reference,
        defaults={
            'seller': profile,
            'amount': amount,
            'currency': currency,
            'status': 'success',
            'billing_period': period,
            'gateway_transaction_id': str(data.get('id') or ''),
            'billed_at': billed_at,
        },
    )
    from .subscriptions import activate_subscription_payment
    return bool(activate_subscription_payment(payment, data))


def _subscription_webhook_record(event, event_type, data):
    reference = data.get('reference') or str(data.get('id') or '')
    raw_id = f'{event_type}:{reference}:{data.get("id", "")}'
    event_id = f'subscription:{hashlib.sha256(raw_id.encode()).hexdigest()}'
    safe_payload = {
        'event': event_type,
        'data': {
            key: data.get(key)
            for key in ('id', 'reference', 'status', 'amount', 'currency', 'subscription_code')
            if data.get(key) is not None
        },
    }
    return PaystackWebhookEvent.objects.get_or_create(
        event_id=event_id,
        defaults={'event_type': event_type, 'payload': safe_payload},
    )


@seller_required
@require_POST
def start_subscription_view(request):
    profile = request.user.profile
    billing_period = request.POST.get('billing_period', 'monthly')
    billing_interval = Subscription.BILLING_ANNUAL if billing_period in {'annual', 'yearly'} else billing_period
    plan_slug = request.POST.get('plan_slug', 'pro').strip().lower()
    if billing_interval not in {Subscription.BILLING_MONTHLY, Subscription.BILLING_ANNUAL}:
        messages.error(request, 'Choose a valid subscription period.')
        return redirect('subscription_plans')
    plan = SubscriptionPlan.objects.filter(slug=plan_slug, is_active=True, is_visible=True).first()
    if not plan or plan.slug == 'free':
        messages.error(request, 'Choose an available paid plan.')
        return redirect('subscription_plans')
    currency = plan.currency.upper()
    configured_currency = settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
    if not settings.PAYSTACK_SECRET_KEY or currency != configured_currency:
        messages.error(request, 'Paystack billing is not configured for that plan currency.')
        return redirect('subscription_plans')
    configured_amount = plan.price_for(billing_interval)
    expected_amount = _minor_units(configured_amount, currency)
    if configured_amount <= 0:
        messages.error(request, 'This subscription period does not have a valid price configured.')
        return redirect('subscription_plans')

    existing_recurring_subscriptions = Subscription.objects.filter(
        seller=profile,
        status__in=Subscription.LIVE_STATUSES,
        automatic_renewal=True,
        cancel_at_period_end=False,
    ).order_by('-created_at')
    for existing_recurring in existing_recurring_subscriptions:
        if (
            not profile.paystack_email_token
            or not existing_recurring.provider_subscription_reference
        ):
            messages.error(request, 'Your existing Paystack renewal could not be disabled. Contact support before changing plans.')
            return redirect('subscription_dashboard')
        try:
            _paystack_request('/subscription/disable', method='POST', payload={
                'code': existing_recurring.provider_subscription_reference,
                'token': profile.paystack_email_token,
            })
        except (urllib.error.URLError, TimeoutError, ValueError):
            messages.error(request, 'Your existing Paystack renewal could not be disabled. Please try again or contact support.')
            return redirect('subscription_dashboard')
        previous_status = existing_recurring.status
        existing_recurring.status = 'cancel_at_period_end'
        existing_recurring.cancel_at_period_end = True
        existing_recurring.automatic_renewal = False
        existing_recurring.save(update_fields=[
            'status', 'cancel_at_period_end', 'automatic_renewal', 'updated_at',
        ])
        SubscriptionEvent.objects.create(
            subscription=existing_recurring,
            event_type='legacy_renewal_disabled',
            previous_state=previous_status,
            new_state=existing_recurring.status,
            source='system',
        )

    reference = f'lh-sub-{profile.pk}-{uuid4().hex}'
    subscription = Subscription.objects.create(
        seller=profile,
        plan=plan,
        billing_interval=billing_interval,
        status='pending',
        price=configured_amount,
        currency=currency,
        commission_percent=plan.commission_percent,
        payment_provider='paystack',
    )
    payment = SubscriptionPayment.objects.create(
        subscription=subscription,
        seller=profile,
        amount=configured_amount,
        currency=currency,
        reference=reference,
        status='pending',
    )
    invoice = SubscriptionInvoice.objects.create(
        invoice_number=f'LH-SUB-{timezone.now():%Y%m%d}-{uuid4().hex[:8].upper()}',
        seller=profile,
        subscription=subscription,
        payment=payment,
        amount=configured_amount,
        currency=currency,
        status='open',
        line_items=[{
            'description': f'{plan.name} ({billing_interval})',
            'amount': str(configured_amount),
            'currency': currency,
        }],
    )
    try:
        payload = {
            'email': request.user.email,
            'amount': expected_amount,
            'currency': currency,
            'reference': reference,
            'callback_url': settings.PAYSTACK_CALLBACK_URL or request.build_absolute_uri(reverse('paystack_subscription_callback')),
            'metadata': {
                'user_id': request.user.pk,
                'purpose': 'platform_subscription',
                'billing_period': billing_interval,
                'plan_slug': plan.slug,
                'subscription_id': subscription.pk,
                'invoice_number': invoice.invoice_number,
            },
        }
        data = _paystack_request('/transaction/initialize', method='POST', payload=payload)
        if not data.get('authorization_url'):
            raise ValueError('Paystack did not return a checkout URL.')
        customer = data.get('customer') or {}
        subscription.provider_customer_reference = (
            customer.get('customer_code', '') if isinstance(customer, dict) else ''
        )
        subscription.save(update_fields=['provider_customer_reference', 'updated_at'])
        profile.paystack_reference = reference
        profile.paystack_plan_code = ''
        profile.paystack_billing_period = 'yearly' if billing_interval == Subscription.BILLING_ANNUAL else 'monthly'
        profile.paystack_expected_amount = expected_amount
        if not profile.has_paid_plan():
            profile.subscription_status = 'pending'
        profile.save(update_fields=[
            'paystack_reference', 'subscription_status', 'paystack_plan_code',
            'paystack_billing_period', 'paystack_expected_amount',
            'updated_at',
        ])
        response = redirect(data['authorization_url'])
        response.status_code = 303
        return response
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
        subscription.status = 'incomplete'
        subscription.save(update_fields=['status', 'updated_at'])
        payment.status = 'failed'
        payment.failure_reason = 'Paystack could not initialize this subscription payment.'
        payment.save(update_fields=['status', 'failure_reason'])
        invoice.status = 'void'
        invoice.save(update_fields=['status'])
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event_type='checkout_initialization_failed',
            previous_state='pending',
            new_state='incomplete',
            source='paystack',
        )
        logger.warning('Paystack subscription initialization failed for %s: %s', reference, type(exc).__name__)
        messages.error(request, 'Unable to start Paystack checkout right now.')
        return redirect('subscription_plans')


@seller_required
@require_POST
def subscription_portal_view(request):
    profile = request.user.profile
    subscription = Subscription.objects.filter(
        seller=profile,
        status__in=Subscription.LIVE_STATUSES,
    ).order_by('-created_at').first()
    if subscription:
        if subscription.status == 'cancel_at_period_end':
            messages.info(request, 'Your subscription is already set to cancel at the end of its billing period.')
            return redirect('subscription_dashboard')
        if subscription.automatic_renewal:
            if (
                not settings.PAYSTACK_SECRET_KEY
                or not profile.paystack_email_token
                or not subscription.provider_subscription_reference
            ):
                messages.error(request, 'Paystack subscription cancellation is unavailable for this account.')
                return redirect('subscription_dashboard')
            try:
                _paystack_request('/subscription/disable', method='POST', payload={
                    'code': subscription.provider_subscription_reference,
                    'token': profile.paystack_email_token,
                })
            except (urllib.error.URLError, TimeoutError, ValueError):
                messages.error(request, 'Paystack could not cancel this subscription. Please try again later.')
                return redirect('subscription_dashboard')
        old_status = subscription.status
        subscription.status = 'cancel_at_period_end'
        subscription.cancel_at_period_end = True
        subscription.automatic_renewal = False
        subscription.save(update_fields=[
            'status', 'cancel_at_period_end', 'automatic_renewal', 'updated_at',
        ])
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event_type='cancellation_scheduled',
            previous_state=old_status,
            new_state='cancel_at_period_end',
            source='seller',
        )
        profile.subscription_status = 'cancel_at_period_end'
        profile.save(update_fields=['subscription_status', 'updated_at'])
        messages.success(request, 'Renewal canceled. Your paid features remain available through the current billing period.')
        return redirect('subscription_dashboard')
    if not settings.PAYSTACK_SECRET_KEY or not profile.paystack_subscription_code or not profile.paystack_email_token:
        messages.error(request, 'Paystack subscription cancellation is unavailable for this account.')
        return redirect('subscription_plans')
    try:
        _paystack_request('/subscription/disable', method='POST', payload={
            'code': profile.paystack_subscription_code,
            'token': profile.paystack_email_token,
        })
        profile.subscription_status = 'canceled'
        profile.is_premium = False
        profile.save(update_fields=['subscription_status', 'is_premium', 'updated_at'])
        messages.success(request, 'Your subscription was canceled. Your free-plan limits now apply.')
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Paystack could not cancel this subscription. Please use the cancellation link in your Paystack email.')
    return redirect('subscription_plans')


@seller_required
@require_POST
def subscription_reactivate_view(request):
    profile = request.user.profile
    subscription = Subscription.objects.filter(
        seller=profile,
        status='cancel_at_period_end',
        cancel_at_period_end=True,
        current_period_end__gt=timezone.now(),
    ).order_by('-created_at').first()
    if not subscription:
        messages.error(request, 'There is no eligible subscription to reactivate.')
        return redirect('subscription_dashboard')
    if not subscription.automatic_renewal or not subscription.provider_subscription_reference:
        messages.error(request, 'This subscription uses manual renewal. Start a new paid term from the plans page.')
        return redirect('subscription_plans')
    try:
        _paystack_request('/subscription/enable', method='POST', payload={
            'code': subscription.provider_subscription_reference,
            'token': profile.paystack_email_token,
        })
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Paystack could not reactivate this subscription.')
        return redirect('subscription_dashboard')
    subscription.status = 'active'
    subscription.cancel_at_period_end = False
    subscription.canceled_at = None
    subscription.save(update_fields=['status', 'cancel_at_period_end', 'canceled_at', 'updated_at'])
    profile.subscription_status = 'active'
    profile.save(update_fields=['subscription_status', 'updated_at'])
    SubscriptionEvent.objects.create(
        subscription=subscription,
        event_type='reactivated',
        previous_state='cancel_at_period_end',
        new_state='active',
        source='seller',
    )
    messages.success(request, 'Your subscription has been reactivated.')
    return redirect('subscription_dashboard')


@seller_required
@require_POST
def renew_subscription_invoice_view(request, pk):
    profile = request.user.profile
    invoice = get_object_or_404(
        SubscriptionInvoice.objects.select_related('subscription'),
        pk=pk,
        seller=profile,
        status='open',
    )
    subscription = invoice.subscription
    if subscription.automatic_renewal:
        messages.error(request, 'This subscription is already set up for automatic renewal.')
        return redirect('subscription_dashboard')
    if not settings.PAYSTACK_SECRET_KEY:
        messages.error(request, 'Paystack billing is not configured.')
        return redirect('subscription_dashboard')

    payment = invoice.payment
    if payment and payment.status == 'pending':
        messages.info(request, 'This invoice already has a pending Paystack payment.')
        return redirect('subscription_dashboard')
    reference = f'lh-renew-{profile.pk}-{uuid4().hex}'
    payment = SubscriptionPayment.objects.create(
        subscription=subscription,
        seller=profile,
        amount=invoice.amount,
        currency=invoice.currency,
        reference=reference,
        status='pending',
        billing_period_start=invoice.billing_period_start,
        billing_period_end=invoice.billing_period_end,
        provider_metadata={'manual_renewal': True},
    )
    invoice.payment = payment
    invoice.save(update_fields=['payment'])
    try:
        result = _paystack_request('/transaction/initialize', method='POST', payload={
            'email': request.user.email,
            'amount': _minor_units(invoice.amount, invoice.currency),
            'currency': invoice.currency,
            'reference': reference,
            'callback_url': settings.PAYSTACK_CALLBACK_URL or request.build_absolute_uri(
                reverse('paystack_subscription_callback')
            ),
            'metadata': {
                'purpose': 'subscription_manual_renewal',
                'subscription_id': subscription.pk,
                'invoice_number': invoice.invoice_number,
            },
        })
        if not result.get('authorization_url'):
            raise ValueError('Paystack did not return a checkout URL.')
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError):
        payment.status = 'failed'
        payment.failure_reason = 'Paystack could not initialize the renewal payment.'
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, 'Unable to start the renewal payment. Please try again.')
        return redirect('subscription_dashboard')
    response = redirect(result['authorization_url'])
    response.status_code = 303
    return response


@seller_required
def subscription_invoice_view(request, pk):
    invoice = get_object_or_404(
        SubscriptionInvoice.objects.select_related(
            'subscription__plan', 'seller__user', 'payment',
        ),
        pk=pk,
        seller=request.user.profile,
    )
    return render(request, 'payments/subscription_invoice.html', {
        'invoice': invoice,
    })


@seller_required
def subscription_receipt_view(request, pk):
    invoice = get_object_or_404(
        SubscriptionInvoice.objects.select_related(
            'subscription__plan', 'seller__user', 'payment',
        ),
        pk=pk,
        seller=request.user.profile,
        status='paid',
        payment__status='success',
    )
    return render(request, 'payments/subscription_receipt.html', {
        'invoice': invoice,
        'payment': invoice.payment,
    })


def paystack_subscription_callback_view(request):
    profile = request.user.profile if request.user.is_authenticated else None
    reference = request.GET.get('reference', '')
    if not profile or not reference:
        return HttpResponseBadRequest('Invalid subscription reference.')
    if not settings.PAYSTACK_SECRET_KEY:
        return HttpResponseBadRequest('Subscription verification is unavailable.')
    payment = SubscriptionPayment.objects.filter(reference=reference, seller=profile).first()
    if payment:
        try:
            verified = _paystack_request(f'/transaction/verify/{reference}')
        except (urllib.error.URLError, TimeoutError, ValueError):
            messages.error(request, 'Could not verify your Paystack transaction. Your subscription remains pending.')
            return redirect('subscription_plans')
        from .subscriptions import activate_subscription_payment
        activated = activate_subscription_payment(payment, verified)
        if activated:
            messages.success(request, 'Your subscription is active.')
            return redirect('subscription_dashboard')
        messages.error(request, 'Paystack could not confirm the expected subscription payment.')
        return redirect('subscription_plans')
    if not hmac.compare_digest(reference, profile.paystack_reference):
        return HttpResponseBadRequest('Invalid subscription reference.')
    try:
        data = _paystack_request(f'/transaction/verify/{reference}')
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Could not verify your Paystack transaction. Please contact support.')
        return redirect('subscription_plans')
    expected_amount = profile.paystack_expected_amount
    expected_currency = settings.PAYSTACK_SUBSCRIPTION_CURRENCY
    if (data.get('status') != 'success'
            or str(data.get('reference')) != reference
            or (expected_amount and int(data.get('amount') or 0) != expected_amount)
            or (expected_currency and data.get('currency') != expected_currency)
            or data.get('plan_object', {}).get('plan_code', profile.paystack_plan_code) != profile.paystack_plan_code):
        messages.error(request, 'Paystack could not confirm the expected subscription payment.')
        return redirect('subscription_plans')
    if int(data.get('amount') or 0) != expected_amount or data.get('currency') != expected_currency:
        messages.error(request, 'Paystack could not confirm the expected subscription payment.')
        return redirect('subscription_plans')
    if not _record_subscription_payment(profile, reference, data):
        messages.error(request, 'Paystack could not confirm the expected subscription payment.')
        return redirect('subscription_plans')
    messages.success(request, 'Your subscription is active.')
    return redirect('subscription_dashboard')


@csrf_exempt
@require_POST
def paystack_subscription_webhook_view(request):
    secret = settings.PAYSTACK_WEBHOOK_SECRET or settings.PAYSTACK_SECRET_KEY
    signature = request.headers.get('x-paystack-signature', '')
    expected = hmac.new(secret.encode(), request.body, hashlib.sha512).hexdigest() if secret else ''
    if not expected or not hmac.compare_digest(signature, expected):
        return HttpResponse(status=400)
    try:
        event = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return HttpResponseBadRequest()

    event_type = event.get('event', '')
    data = event.get('data') or {}
    with transaction.atomic():
        record, created = _subscription_webhook_record(event, event_type, data)
        if not created and record.processed:
            return HttpResponse(status=200)
        record.attempts += 1
        subscription_data = data.get('subscription') or {}
        subscription_code = (
            subscription_data.get('subscription_code')
            if isinstance(subscription_data, dict) else ''
        ) or data.get('subscription_code', '')
        if event_type == 'subscription.create' and subscription_code:
            subscription_record = Subscription.objects.select_for_update().filter(
                provider_subscription_reference=subscription_code,
            ).first()
            if not subscription_record:
                customer = data.get('customer') or {}
                customer_email = customer.get('email', '').strip() if isinstance(customer, dict) else ''
                subscription_record = Subscription.objects.filter(
                    seller__user__email__iexact=customer_email,
                    status__in=(*Subscription.LIVE_STATUSES, 'pending'),
                ).order_by('-created_at').first() if customer_email else None
            if subscription_record:
                authorization = data.get('authorization') or {}
                subscription_record.automatic_renewal = bool(
                    subscription_data.get('status') == 'active'
                    or (isinstance(authorization, dict) and authorization.get('reusable'))
                )
                subscription_record.provider_subscription_reference = subscription_code
                subscription_record.save(update_fields=[
                    'automatic_renewal', 'provider_subscription_reference', 'updated_at',
                ])
                SubscriptionEvent.objects.create(
                    subscription=subscription_record,
                    event_type='automatic_renewal_confirmed',
                    previous_state=subscription_record.status,
                    new_state=subscription_record.status,
                    source='paystack',
                )
                profile = subscription_record.seller
                profile.paystack_subscription_code = subscription_code
                profile.save(update_fields=['paystack_subscription_code', 'updated_at'])
        elif event_type in {'charge.success', 'invoice.payment_success'}:
            reference = data.get('reference')
            if reference:
                try:
                    verified = _paystack_request(f'/transaction/verify/{reference}')
                except (urllib.error.URLError, TimeoutError, ValueError):
                    record.processing_error = 'Paystack subscription verification failed.'
                    record.save(update_fields=['attempts', 'processing_error'])
                    logger.warning('Could not verify subscription webhook %s', record.event_id)
                    return HttpResponse(status=503)
                payment = SubscriptionPayment.objects.filter(reference=reference).first()
                if payment is None and subscription_code:
                    subscription_record = Subscription.objects.filter(
                        provider_subscription_reference=subscription_code,
                        status__in=Subscription.LIVE_STATUSES,
                    ).select_related('seller').first()
                    if subscription_record:
                        payment, _ = SubscriptionPayment.objects.get_or_create(
                            reference=reference,
                            defaults={
                                'subscription': subscription_record,
                                'seller': subscription_record.seller,
                                'amount': subscription_record.price,
                                'currency': subscription_record.currency,
                                'status': 'pending',
                            },
                        )
                        if payment.status == 'pending':
                            payment.billing_period_start = subscription_record.current_period_end
                            payment.billing_period_end = current_period_end(
                                timezone.now(), subscription_record.billing_interval,
                            )
                            payment.save(update_fields=['billing_period_start', 'billing_period_end'])
                            SubscriptionInvoice.objects.get_or_create(
                                payment=payment,
                                defaults={
                                    'invoice_number': f'LH-SUB-{timezone.now():%Y%m%d}-{uuid4().hex[:8].upper()}',
                                    'seller': subscription_record.seller,
                                    'subscription': subscription_record,
                                    'amount': payment.amount,
                                    'currency': payment.currency,
                                    'status': 'open',
                                    'billing_period_start': payment.billing_period_start,
                                    'billing_period_end': payment.billing_period_end,
                                    'line_items': [{
                                        'description': f'{subscription_record.plan.name} renewal',
                                        'amount': str(payment.amount),
                                        'currency': payment.currency,
                                    }],
                                },
                            )
                if payment:
                    from .subscriptions import activate_subscription_payment
                    if not activate_subscription_payment(payment, verified):
                        record.processing_error = 'Subscription transaction did not match the recorded amount and currency.'
                        record.save(update_fields=['attempts', 'processing_error'])
                        return HttpResponse(status=400)
                else:
                    customer = data.get('customer') or {}
                    customer_email = customer.get('email', '').lower() if isinstance(customer, dict) else ''
                    profile = UserProfile.objects.filter(
                        user__email__iexact=customer_email,
                        paystack_reference=reference,
                    ).first()
                    if profile and not _record_subscription_payment(profile, reference, verified):
                        record.processing_error = 'Verified payment did not match the legacy subscription amount or currency.'
                        record.save(update_fields=['attempts', 'processing_error'])
                        return HttpResponse(status=400)
        elif event_type in {'subscription.disable', 'invoice.payment_failed'}:
            code = subscription_code
            subscription_record = Subscription.objects.select_for_update().filter(
                provider_subscription_reference=code,
            ).first() if code else None
            profile = subscription_record.seller if subscription_record else (
                UserProfile.objects.filter(paystack_subscription_code=code).first() if code else None
            )
            if subscription_record:
                previous_status = subscription_record.status
                if event_type == 'subscription.disable':
                    subscription_record.automatic_renewal = False
                    if subscription_record.current_period_end and subscription_record.current_period_end > timezone.now():
                        subscription_record.status = 'cancel_at_period_end'
                        subscription_record.cancel_at_period_end = True
                    else:
                        grace_days = max(0, int(settings.SUBSCRIPTION_DEFAULT_GRACE_DAYS))
                        subscription_record.status = 'grace_period' if grace_days else 'expired'
                        subscription_record.cancel_at_period_end = False
                        subscription_record.grace_period_ends_at = (
                            (subscription_record.current_period_end or timezone.now())
                            + timedelta(days=grace_days)
                            if grace_days else None
                        )
                        if not grace_days:
                            subscription_record.canceled_at = timezone.now()
                else:
                    grace_days = max(0, int(settings.SUBSCRIPTION_DEFAULT_GRACE_DAYS))
                    subscription_record.status = 'grace_period' if grace_days else 'past_due'
                    subscription_record.last_failed_payment_at = timezone.now()
                    if grace_days:
                        grace_start = max(
                            subscription_record.current_period_end or timezone.now(),
                            timezone.now(),
                        )
                        subscription_record.grace_period_ends_at = grace_start + timedelta(days=grace_days)
                    else:
                        subscription_record.grace_period_ends_at = None
                subscription_record.save()
                SubscriptionEvent.objects.create(
                    subscription=subscription_record,
                    event_type='canceled' if event_type == 'subscription.disable' else 'payment_failed',
                    previous_state=previous_status,
                    new_state=subscription_record.status,
                    source='paystack',
                )
            if profile:
                profile.subscription_status = (
                    subscription_record.status if event_type == 'subscription.disable' and subscription_record
                    else ('grace_period' if subscription_record and subscription_record.status == 'grace_period' else 'past_due')
                )
                profile.is_premium = (
                    bool(subscription_record and subscription_record.status in Subscription.LIVE_STATUSES)
                    if event_type == 'subscription.disable'
                    else True
                )
                profile.save(update_fields=['subscription_status', 'is_premium', 'updated_at'])
                if event_type == 'invoice.payment_failed' and data.get('reference'):
                    SubscriptionBillingEvent.objects.get_or_create(
                        reference=data['reference'],
                        defaults={
                            'seller': profile,
                            'amount': int(data.get('amount') or profile.paystack_expected_amount),
                            'currency': data.get('currency') or settings.PAYSTACK_SUBSCRIPTION_CURRENCY,
                            'status': 'failed',
                            'billing_period': profile.paystack_billing_period,
                        },
                    )
                    if subscription_record:
                        SubscriptionPayment.objects.get_or_create(
                            reference=data['reference'],
                            defaults={
                                'subscription': subscription_record,
                                'seller': profile,
                                'amount': subscription_record.price,
                                'currency': subscription_record.currency,
                                'status': 'failed',
                                'failure_reason': 'Paystack reported a failed renewal.',
                            },
                        )
        record.processed = True
        record.processing_error = ''
        record.processed_at = timezone.now()
        record.save(update_fields=['attempts', 'processed', 'processing_error', 'processed_at'])
    return HttpResponse(status=200)


import json
from decimal import Decimal
from django.shortcuts import redirect, get_object_or_404, render
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.conf import settings
from django.core.mail import send_mail
from django.contrib import messages

from products.forms import CheckoutForm

stripe.api_key = settings.STRIPE_SECRET_KEY


@login_required
def create_checkout_view(request, pk):
    """Free claims continue locally; paid purchases must use a configured Paystack account."""
    product = get_object_or_404(Product, pk=pk, is_active=True, profile__store_visible=True)
    if request.method == 'POST' and product.total_price_with_shipping() > 0 and product.currency.upper() != 'USD':
        return paystack_product_initialize_view(request, pk)
    is_physical = product.is_physical()

    if request.method == 'POST':
        if is_physical and product.inventory_count is not None and product.inventory_count < 1:
            messages.error(request, 'This product is currently out of stock.')
            return redirect('product_detail', pk=pk)
        form = CheckoutForm(request.POST, is_physical=is_physical)
        if form.is_valid():
            try:
                lines = parse_lines(request, product)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('product_detail', pk=pk)

            buyer_name = form.cleaned_data['buyer_name']
            buyer_email = request.user.email or form.cleaned_data['buyer_email']
            shipping_address = form.cleaned_data.get('shipping_address', '')
            shipping_city = form.cleaned_data.get('shipping_city', '')
            shipping_state = form.cleaned_data.get('shipping_state', '')
            shipping_zip = form.cleaned_data.get('shipping_zip', '')
            shipping_country = form.cleaned_data.get('shipping_country', 'US')

            total_amount = sum(
                (product.price * quantity for _color, _size, quantity in lines),
                Decimal('0.00'),
            ) + (product.shipping_fee if is_physical else Decimal('0.00'))
            from products.models import Coupon
            coupon = None
            discount_amount = Decimal('0.00')
            coupon_code = request.POST.get('coupon_code', '').strip().upper()
            if coupon_code:
                from accounts.entitlements import can_use_feature
                if not can_use_feature(product.profile, 'discount_coupons'):
                    messages.error(request, 'Discount coupons are available on a paid creator plan.')
                    return redirect('product_detail', pk=pk)
                coupon = Coupon.objects.filter(profile=product.profile, code=coupon_code).first()
                discount_amount = coupon.calculate_discount(product, total_amount) if coupon else None
                if discount_amount is None:
                    messages.error(request, 'That coupon is invalid or is not available for this product.')
                    return redirect('product_detail', pk=pk)
                total_amount -= discount_amount

            if total_amount <= 0 and coupon:
                order = create_order_with_items(
                    product,
                    lines,
                    buyer=request.user,
                    buyer_name=buyer_name,
                    buyer_email=buyer_email,
                    amount_paid=Decimal('0.00'),
                    currency=product.currency,
                    coupon=coupon,
                    discount_amount=discount_amount,
                    is_paid=False,
                    shipping_address=shipping_address,
                    shipping_city=shipping_city,
                    shipping_state=shipping_state,
                    shipping_zip=shipping_zip,
                    shipping_country=shipping_country,
                    fulfillment_status='unfulfilled' if is_physical else 'processing',
                )
                _confirm_paid_order(order)
                if not order.is_paid:
                    messages.error(request, 'This coupon just reached its usage limit. Please try another coupon.')
                    return redirect('product_detail', pk=pk)
                return redirect('buyer_order_detail', token=order.download_token)

            if total_amount <= 0 and not coupon:
                order = create_order_with_items(
                    product,
                    lines,
                    buyer=request.user,
                    buyer_name=buyer_name,
                    buyer_email=buyer_email,
                    amount_paid=Decimal('0.00'),
                    currency=product.currency,
                    is_paid=False,
                    shipping_address=shipping_address,
                    shipping_city=shipping_city,
                    shipping_state=shipping_state,
                    shipping_zip=shipping_zip,
                    shipping_country=shipping_country,
                    fulfillment_status='unfulfilled' if is_physical else 'delivered'
                )
                order = _confirm_paid_order(order)
                if not order.is_paid:
                    messages.error(request, 'This product just sold out. Please try again later.')
                    return redirect('product_detail', pk=pk)
                return redirect('buyer_order_detail', token=order.download_token)

            # Paid items are routed to Paystack checkout above.
            order = create_order_with_items(
                product,
                lines,
                buyer=request.user,
                buyer_name=buyer_name,
                buyer_email=buyer_email,
                amount_paid=total_amount,
                currency=product.currency,
                coupon=coupon,
                discount_amount=discount_amount,
                is_paid=False,
                shipping_address=shipping_address,
                shipping_city=shipping_city,
                shipping_state=shipping_state,
                shipping_zip=shipping_zip,
                shipping_country=shipping_country,
                fulfillment_status='unfulfilled' if is_physical else 'processing'
            )
            if not settings.STRIPE_SECRET_KEY or settings.STRIPE_SECRET_KEY.startswith('sk_test_your'):
                order.delete()
                messages.error(request, 'USD checkout is not configured yet. Set STRIPE_PUBLIC_KEY and STRIPE_SECRET_KEY in your .env file with real keys from your Stripe dashboard (https://dashboard.stripe.com/apikeys).')
                return redirect('product_detail', pk=pk)

            try:
                commission_settings = CommissionSettings.current()
                from .commission import resolve_commission
                commission_snapshot = resolve_commission(product, order.display_currency, order.shipping_country)
                commission_percent = commission_snapshot['percent']
                commission, seller_share = calculate_marketplace_shares(total_amount, commission_percent, commission_snapshot['fixed'])
                stripe_payment = StripePayment.objects.create(
                    order=order, reference=f'lh-stripe-order-{order.pk}-{uuid4().hex}',
                    currency=order.display_currency, gross_amount=total_amount,
                    commission_percent_snapshot=commission_percent,
                    commission_fixed_snapshot=commission_snapshot['fixed'],
                    commission_rule_snapshot=commission_snapshot['rule_id'],
                    seller_plan_snapshot=commission_snapshot['plan_name'],
                    platform_commission=commission, seller_amount=seller_share,
                    fee_allocation=commission_settings.payment_fee_allocation,
                )
                line_items = [{'price_data': {'currency': product.currency.lower(), 'unit_amount': int(total_amount * 100), 'product_data': {'name': product.title, 'description': f'{product.get_product_type_display()} by @{product.profile.username_slug}'}}, 'quantity': 1}]
                session = stripe.checkout.Session.create(
                    payment_method_types=['card'], line_items=line_items, mode='payment', customer_email=buyer_email,
                    metadata={'order_id': order.pk, 'product_id': product.pk, 'order_token': str(order.download_token)},
                    success_url=settings.SITE_URL + reverse('payment_success') + '?session_id={CHECKOUT_SESSION_ID}',
                    cancel_url=settings.SITE_URL + f'/product/{product.pk}/',
                )
                stripe_payment.checkout_session_id = session.id
                stripe_payment.save(update_fields=['checkout_session_id', 'updated_at'])
                order.stripe_session_id = session.id
                order.save(update_fields=['stripe_session_id'])
                response = redirect(session.url)
                response.status_code = 303
                return response
            except stripe.error.StripeError as e:
                order.delete()
                messages.error(request, f'Payment gateway error: {str(e)}')
                return redirect('product_detail', pk=pk)
        else:
            messages.error(request, 'Please complete all required fields including shipping address.')

    return redirect('product_detail', pk=pk)


def payment_success_view(request):
    """Handle Stripe redirect after payment.

    The order is only confirmed after Stripe itself reports the session as
    paid and the session amount/currency match the order. Anything else
    leaves the order unpaid.
    """
    session_id = request.GET.get('session_id')
    if not session_id or not settings.STRIPE_SECRET_KEY or settings.STRIPE_SECRET_KEY.startswith('sk_test_your'):
        messages.error(request, 'Your payment could not be verified. If you completed payment, it will be confirmed shortly.')
        return redirect('home')
    try:
        session = stripe.checkout.Session.retrieve(session_id)
    except Exception:
        messages.error(request, 'Your payment could not be verified yet. Please check your purchases shortly.')
        return redirect('home')

    order = Order.objects.filter(stripe_session_id=session_id).first()
    if session.payment_status == 'paid':
        if order and _stripe_session_matches_order(session, order):
            if not order.is_paid:
                _confirm_paid_order(order)
                order.refresh_from_db()
            if order.is_paid:
                _confirm_stripe_marketplace_payment(order, session)
                return redirect('buyer_order_detail', token=order.download_token)
        messages.error(request, 'Your payment could not be matched to an order. Please contact the seller.')
        return redirect('home')

    if order:
        messages.info(request, 'Your payment is still pending confirmation. Your download and invoice will appear here once it is confirmed.')
        return redirect('buyer_order_detail', token=order.download_token)
    messages.error(request, 'Your payment has not been completed yet.')
    return redirect('home')


def payment_cancel_view(request):
    """Handle payment cancellation."""
    messages.info(request, 'Payment was cancelled.')
    return redirect('home')


@csrf_exempt
@require_POST
def stripe_webhook_view(request):
    """Handle Stripe webhook events for reliable payment confirmation."""
    payload = request.body
    sig_header = request.META.get('HTTP_STRIPE_SIGNATURE')
    endpoint_secret = settings.STRIPE_WEBHOOK_SECRET

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
    except (ValueError, stripe.error.SignatureVerificationError):
        return HttpResponse(status=400)

    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        if session.get('payment_status') == 'paid':
            metadata = session.get('metadata') or {}
            if metadata.get('purpose') == 'advertising_campaign':
                from .ad_views import confirm_ad_payment
                reference = session.get('client_reference_id') or metadata.get('reference')
                if reference:
                    confirm_ad_payment(reference, {
                        'status': 'success', 'reference': reference,
                        'amount': session.get('amount_total'),
                        'currency': (session.get('currency') or '').upper(),
                        'id': session.get('id'), 'metadata': metadata,
                        'payment_intent': str(session.get('payment_intent') or ''),
                    })
                return HttpResponse(status=200)
            order_id = session.get('metadata', {}).get('order_id')
            if order_id:
                try:
                    order = Order.objects.get(pk=order_id, stripe_session_id=session.get('id', ''))
                    if _stripe_session_matches_order(session, order) and not order.is_paid:
                        _confirm_paid_order(order)
                    if _stripe_session_matches_order(session, order) and order.is_paid:
                        _confirm_stripe_marketplace_payment(order, session)
                except Order.DoesNotExist:
                    pass
    elif event['type'] == 'charge.refunded':
        charge = event['data']['object']
        intent_id = charge.get('payment_intent')
        if intent_id:
            from .models import AdvertisingPayment, AdCampaignEvent
            ad_payment = next((item for item in AdvertisingPayment.objects.filter(provider='stripe', status__in=['success', 'refund_requested', 'partially_refunded']).select_related('campaign', 'campaign__seller') if item.metadata.get('payment_intent') == intent_id), None)
            refunds = (charge.get('refunds') or {}).get('data') or []
            if ad_payment:
                divisor = Decimal('1') if ad_payment.currency in {'JPY', 'KRW'} else Decimal('100')
                for refund in refunds:
                    refund_id = str(refund.get('id') or '')
                    amount = Decimal(refund.get('amount') or 0) / divisor
                    if not refund_id or amount <= 0:
                        continue
                    _entry, created = FinancialLedgerEntry.objects.get_or_create(
                        reference=f'{ad_payment.reference}:refund:{refund_id}',
                        defaults={
                            'seller': ad_payment.campaign.seller,
                            'advertising_payment': ad_payment,
                            'kind': 'refund', 'amount': -amount,
                            'currency': ad_payment.currency,
                            'description': f'Advertising campaign refund: {ad_payment.campaign.name}',
                        },
                    )
                    if created:
                        ad_payment.refunded_amount += amount
                        ad_payment.refund_reference = refund_id
                if ad_payment.refunded_amount:
                    ad_payment.status = 'refunded' if ad_payment.refunded_amount >= ad_payment.amount else 'partially_refunded'
                    ad_payment.save(update_fields=['refunded_amount', 'refund_reference', 'status'])
                    if ad_payment.status == 'refunded':
                        previous = ad_payment.campaign.status
                        ad_payment.campaign.status = 'refunded'
                        ad_payment.campaign.save(update_fields=['status', 'updated_at'])
                        AdCampaignEvent.objects.get_or_create(
                            campaign=ad_payment.campaign, event_type='refund_processed',
                            metadata={'refund_reference': ad_payment.refund_reference},
                            defaults={'previous_status': previous, 'new_status': 'refunded'},
                        )
            else:
                stripe_payment = StripePayment.objects.select_related('order', 'order__product').filter(payment_intent_id=intent_id).first()
                if stripe_payment:
                    divisor = Decimal('1') if stripe_payment.currency in {'JPY', 'KRW'} else Decimal('100')
                    for refund in refunds:
                        refund_id = str(refund.get('id') or '')
                        amount = Decimal(refund.get('amount') or 0) / divisor
                        if not refund_id or amount <= 0:
                            continue
                        _entry, created = FinancialLedgerEntry.objects.get_or_create(
                            reference=f'{stripe_payment.reference}:refund:{refund_id}',
                            defaults={
                                'seller': stripe_payment.order.product.profile,
                                'stripe_payment': stripe_payment, 'kind': 'refund',
                                'amount': -amount, 'currency': stripe_payment.currency,
                                'description': f'Stripe refund for order #{stripe_payment.order_id}',
                            },
                        )
                        if created:
                            stripe_payment.refunded_amount += amount
                            stripe_payment.refund_reference = refund_id
                    if stripe_payment.refunded_amount:
                        stripe_payment.status = 'refunded' if stripe_payment.refunded_amount >= stripe_payment.gross_amount else 'partially_refunded'
                        stripe_payment.save(update_fields=['refunded_amount', 'refund_reference', 'status', 'updated_at'])

    return HttpResponse(status=200)


def _stripe_session_matches_order(session, order):
    expected_cents = int((order.amount_paid * 100).quantize(Decimal('1')))
    amount_total = session.get('amount_total') if isinstance(session, dict) else getattr(session, 'amount_total', None)
    currency = session.get('currency') if isinstance(session, dict) else getattr(session, 'currency', None)
    session_id = session.get('id') if isinstance(session, dict) else getattr(session, 'id', None)
    return session_id == order.stripe_session_id and amount_total == expected_cents and currency == order.display_currency.lower()


@transaction.atomic
def _confirm_stripe_marketplace_payment(order, session):
    payment = StripePayment.objects.select_for_update().filter(order=order, checkout_session_id=order.stripe_session_id).first()
    if not payment:
        return None
    if payment.status == 'success':
        return payment
    payment_intent = session.get('payment_intent') if isinstance(session, dict) else getattr(session, 'payment_intent', None)
    payment.status = 'success'
    payment.payment_intent_id = str(payment_intent or '')
    payment.paid_at = timezone.now()
    payment.save(update_fields=['status', 'payment_intent_id', 'paid_at', 'updated_at'])
    for kind, amount in [('gross_sale', payment.gross_amount), ('sale', payment.seller_amount), ('commission', payment.platform_commission)]:
        FinancialLedgerEntry.objects.get_or_create(
            reference=f'{payment.reference}:{kind}',
            defaults={
                'seller': order.product.profile, 'stripe_payment': payment,
                'kind': kind, 'amount': amount, 'currency': payment.currency,
                'description': f'Stripe order #{order.pk}',
            },
        )
    return payment


def _record_coupon_usage(order):
    from products.models import Coupon, CouponUsage
    coupon = Coupon.objects.select_for_update().get(pk=order.coupon_id)
    existing, created = CouponUsage.objects.get_or_create(coupon=coupon, order=order, defaults={'discount_amount': order.discount_amount})
    if created:
        Coupon.objects.filter(pk=coupon.pk).update(usage_count=F('usage_count') + 1)


def _confirm_paid_order(order):
    from products.models import Coupon
    with transaction.atomic():
        locked = type(order).objects.select_for_update().get(pk=order.pk)
        if locked.is_paid:
            return locked
        product = Product.objects.select_for_update().get(pk=locked.product_id)
        items = list(OrderItem.objects.select_for_update().filter(order=locked))
        if not items:
            items = [OrderItem.objects.create(
                order=locked,
                product=product,
                quantity=1,
                unit_price=product.price,
            )]

        if locked.coupon_id:
            coupon = Coupon.objects.select_for_update().filter(pk=locked.coupon_id).first()
            if not coupon or (coupon.max_uses is not None and coupon.usage_count >= coupon.max_uses):
                return locked

        if product.is_physical():
            total_quantity = sum(item.quantity for item in items)
            if product.inventory_count is not None and product.inventory_count < total_quantity:
                logger.error(
                    'Order %s needs %s units of product %s but only %s remain',
                    locked.pk,
                    total_quantity,
                    product.pk,
                    product.inventory_count,
                )
                return locked

            option_demand = {}
            for item in items:
                if item.color:
                    key = (ProductOption.Kind.COLOR, item.color)
                    option_demand[key] = option_demand.get(key, 0) + item.quantity
                if item.size:
                    key = (ProductOption.Kind.SIZE, item.size)
                    option_demand[key] = option_demand.get(key, 0) + item.quantity
            options = {
                (option.kind, option.label): option
                for option in ProductOption.objects.select_for_update().filter(
                    product=product,
                    kind__in=[kind for kind, _label in option_demand],
                    label__in=[label for _kind, label in option_demand],
                )
            }
            for key, quantity in option_demand.items():
                option = options.get(key)
                if option is None or (option.stock is not None and option.stock < quantity):
                    logger.error(
                        'Order %s requested unavailable product option %s for product %s',
                        locked.pk,
                        key,
                        product.pk,
                    )
                    return locked

            if product.inventory_count is not None:
                product.inventory_count -= total_quantity
                product.save(update_fields=['inventory_count'])
            for key, quantity in option_demand.items():
                option = options[key]
                if option.stock is not None:
                    option.stock -= quantity
                    option.save(update_fields=['stock'])

        if locked.coupon_id:
            _record_coupon_usage(locked)
        locked.is_paid = True
        locked.status = Order.STATUS_CHOICES[1][0]
        locked.paid_at = timezone.now()
        locked.save(update_fields=['is_paid', 'status', 'paid_at'])
    _send_order_confirmation_email(locked)
    _send_seller_new_order_email(locked)
    from accounts.models import notify_user
    notify_user(
        locked.product.profile.user,
        f'New order for {locked.product.title}',
        f'Order #{locked.pk} from {locked.buyer_name} is confirmed.',
        target_url='/dashboard/sales/',
        kind='new_order',
        email=False,
    )
    return locked


def _send_seller_new_order_email(order):
    """Send seller an instant email notification when a purchase is made."""
    seller_user = getattr(getattr(order.product, 'profile', None), 'user', None)
    if not seller_user or not seller_user.email:
        return

    sales_url = f"{settings.SITE_URL}/dashboard/sales/"
    subject = f"🎉 New Order #{order.pk}: {order.product.title}"
    item_type = (
        "Physical Product"
        if order.is_physical()
        else "Online Course"
        if order.product.is_course()
        else "Digital Download"
    )
    shipping_info = f"\nShipping Address:\n{order.shipping_address}\n{order.shipping_city}, {order.shipping_zip} {order.shipping_country}\n" if order.is_physical() else ""

    text_message = f"""Hi {order.product.profile.display_name},

Great news! You just made a new sale on Whosestore! 🚀

Product: {order.product.title} ({item_type})
Amount: {order.display_currency} {order.amount_paid:,.2f}
Buyer: {order.buyer_name} ({order.buyer_email})
Date: {order.created_at.strftime('%B %d, %Y')}
{shipping_info}
View and fulfill this order on your sales dashboard:
{sales_url}

Keep up the great work!
Whosestore Team
"""
    shipping_html = f"<div style='background-color: #f3f4f6; border-radius: 8px; padding: 12px; margin-bottom: 20px; font-size: 13px;'><strong>Shipping To:</strong><br>{order.shipping_address}<br>{order.shipping_city}, {order.shipping_zip} {order.shipping_country}</div>" if order.is_physical() else ""
    html_message = f"""<!DOCTYPE html>
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #fefce8; margin: 0; padding: 24px; color: #1f2937;">
  <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #fef08a; padding: 32px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);">
    <div style="font-size: 20px; font-weight: 800; color: #111827; margin-bottom: 20px;">🛍️ Whosestore</div>
    <div style="display: inline-block; background-color: #dcfce7; color: #166534; font-size: 12px; font-weight: 700; padding: 4px 12px; border-radius: 9999px; margin-bottom: 12px;">New Sale! 🎉</div>
    <h2 style="margin-top: 0; font-size: 22px; font-weight: 800; color: #111827;">You made a sale!</h2>
    <p>Hi <strong>{order.product.profile.display_name}</strong>,</p>
    <p><strong>{order.buyer_name}</strong> just purchased <strong>{order.product.title}</strong>.</p>
    <div style="background-color: #fffbeb; border: 1px solid #fde68a; border-radius: 12px; padding: 18px; margin: 20px 0;">
      <table style="width: 100%; font-size: 14px;">
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Order:</td>
          <td style="font-weight: 700; text-align: right; padding-bottom: 8px;">#{order.pk}</td>
        </tr>
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Item:</td>
          <td style="font-weight: 600; text-align: right; padding-bottom: 8px;">{order.product.title}</td>
        </tr>
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Amount Paid:</td>
          <td style="font-weight: 800; color: #15803d; text-align: right; padding-bottom: 8px;">{order.display_currency} {order.amount_paid:,.2f}</td>
        </tr>
        <tr>
          <td style="color: #6b7280;">Buyer:</td>
          <td style="text-align: right;">{order.buyer_name} &lt;{order.buyer_email}&gt;</td>
        </tr>
      </table>
    </div>
    {shipping_html}
    <div style="text-align: center; margin: 24px 0;">
      <a href="{sales_url}" style="background-color: #facc15; color: #000000; font-weight: 700; font-size: 14px; text-decoration: none; padding: 12px 28px; border-radius: 12px; display: inline-block;">View Sales Dashboard &rarr;</a>
    </div>
    <div style="margin-top: 24px; border-top: 1px solid #f3f4f6; padding-top: 16px; font-size: 11px; color: #9ca3af;">
      Delivered via Whosestore with Resend. Manage notification preferences in your dashboard settings.
    </div>
  </div>
</body>
</html>"""

    try:
        send_mail(
            subject=subject,
            message=text_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[seller_user.email],
            fail_silently=True,
            html_message=html_message,
        )
    except Exception:
        pass


def _send_order_confirmation_email(order):
    """Send buyer an official order confirmation & tracking/download link."""
    order_url = f"{settings.SITE_URL}/order/{order.download_token}/"
    buyer_dashboard_url = f"{settings.SITE_URL}/buyer/dashboard/?email={order.buyer_email}"
    invoice_url = f"{settings.SITE_URL}/invoices/order/{order.pk}/"
    subject = f"Order #{order.pk} Confirmed: {order.product.title}"

    item_type = (
        "Physical Product"
        if order.is_physical()
        else "Online Course"
        if order.product.is_course()
        else "Digital Download"
    )
    shipping_info = f"\nShipping To:\n{order.shipping_address}\n{order.shipping_city}, {order.shipping_zip} {order.shipping_country}\n" if order.is_physical() else ""

    message = f"""Hi {order.buyer_name},

Thank you for your order! 🎉

Product: {order.product.title} ({item_type})
Seller: {order.product.profile.display_name} (@{order.product.profile.username_slug})
Total Amount: {order.display_currency} {order.amount_paid:,.2f}
Order Date: {order.created_at.strftime('%B %d, %Y')}
{shipping_info}
Track your order status and access your download:
{order_url}

View your official invoice and receipt:
{invoice_url}

Access all your purchases on your Buyer Dashboard:
{buyer_dashboard_url}

Thank you for shopping on Whosestore!
"""
    shipping_html = f"<div style='background-color: #f3f4f6; border-radius: 8px; padding: 12px; margin-bottom: 20px; font-size: 13px;'><strong>Shipping To:</strong><br>{order.shipping_address}<br>{order.shipping_city}, {order.shipping_zip} {order.shipping_country}</div>" if order.is_physical() else ""
    html_message = f"""<!DOCTYPE html>
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #fefce8; margin: 0; padding: 24px; color: #1f2937;">
  <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #fef08a; padding: 32px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);">
    <div style="font-size: 20px; font-weight: 800; color: #111827; margin-bottom: 20px;">🛍️ Whosestore</div>
    <div style="display: inline-block; background-color: #dcfce7; color: #166534; font-size: 12px; font-weight: 700; padding: 4px 12px; border-radius: 9999px; margin-bottom: 12px;">Order Confirmed 🎉</div>
    <h2 style="margin-top: 0; font-size: 22px; font-weight: 800; color: #111827;">Thank you for your order!</h2>
    <p>Hi <strong>{order.buyer_name}</strong>,</p>
    <p>Your order with <strong>@{order.product.profile.username_slug}</strong> has been successfully processed.</p>
    <div style="background-color: #fffbeb; border: 1px solid #fde68a; border-radius: 12px; padding: 18px; margin: 20px 0;">
      <table style="width: 100%; font-size: 14px;">
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Order:</td>
          <td style="font-weight: 700; text-align: right; padding-bottom: 8px;">#{order.pk}</td>
        </tr>
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Product:</td>
          <td style="font-weight: 600; text-align: right; padding-bottom: 8px;">{order.product.title}</td>
        </tr>
        <tr>
          <td style="color: #6b7280; padding-bottom: 8px;">Type:</td>
          <td style="text-align: right; padding-bottom: 8px;">{item_type}</td>
        </tr>
        <tr>
          <td style="color: #6b7280;">Total Paid:</td>
          <td style="font-weight: 800; color: #111827; text-align: right;">{order.display_currency} {order.amount_paid:,.2f}</td>
        </tr>
      </table>
    </div>
    {shipping_html}
    <div style="text-align: center; margin: 24px 0;">
      <a href="{order_url}" style="background-color: #facc15; color: #000000; font-weight: 700; font-size: 14px; text-decoration: none; padding: 12px 28px; border-radius: 12px; display: inline-block;">Track Order &amp; Downloads &rarr;</a>
    </div>
    <div style="text-align: center; margin-bottom: 20px;">
      <a href="{buyer_dashboard_url}" style="color: #b45309; font-size: 13px; font-weight: 600; text-decoration: underline;">Open My Buyer Dashboard</a> &middot;
      <a href="{invoice_url}" style="color: #6b7280; font-size: 13px; text-decoration: underline;">View Invoice</a>
    </div>
    <div style="margin-top: 24px; border-top: 1px solid #f3f4f6; padding-top: 16px; font-size: 11px; color: #9ca3af;">
      Delivered via Whosestore with Resend. Questions? Message the seller from your order tracking page.
    </div>
  </div>
</body>
</html>"""

    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[order.buyer_email],
            fail_silently=True,
            html_message=html_message,
        )
    except Exception:
        pass
