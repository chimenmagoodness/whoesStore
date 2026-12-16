from decimal import Decimal
from urllib.parse import urlencode

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import PaystackPayment, PaystackSettlement
from .paystack import paystack_request


def _major_amount(value):
    try:
        return (Decimal(str(value or 0)) / Decimal('100')).quantize(Decimal('0.01'))
    except Exception:
        return Decimal('0.00')


def _provider_date(value):
    return parse_datetime(value) if isinstance(value, str) else None


def _settlement_list(subaccount_id, page=1, per_page=100):
    query = urlencode({'subaccount': subaccount_id, 'page': page, 'perPage': per_page})
    data = paystack_request('/settlement?' + query)
    return data if isinstance(data, list) else []


def _settlement_transactions(settlement_id, page=1, per_page=100):
    query = urlencode({'page': page, 'perPage': per_page})
    data = paystack_request(f'/settlement/{settlement_id}/transactions?' + query)
    return data if isinstance(data, list) else []


def sync_seller_settlements(payout_account, *, max_settlements=25):
    """Sync recent provider settlement records and attach matching transaction references."""
    if not payout_account.paystack_subaccount_id:
        raise ValueError('The seller account has no Paystack subaccount ID to reconcile.')
    records = _settlement_list(payout_account.paystack_subaccount_id)
    synced = 0
    for data in records[:max_settlements]:
        settlement_id = str(data.get('id') or '').strip()
        if not settlement_id:
            continue
        currency = str(data.get('currency') or payout_account.currency).upper()
        provider_status = str(data.get('status') or 'pending').lower()
        status = provider_status if provider_status in {'pending', 'processing', 'success', 'failed'} else 'pending'
        provider_transactions = _settlement_transactions(settlement_id)
        with transaction.atomic():
            settlement, _created = PaystackSettlement.objects.update_or_create(
                payout_account=payout_account,
                provider_settlement_id=settlement_id,
                defaults={
                    'currency': currency,
                    'status': status,
                    'total_amount': _major_amount(data.get('total_amount')),
                    'effective_amount': _major_amount(data.get('effective_amount')),
                    'total_fees': _major_amount(data.get('total_fees')),
                    'total_processed': _major_amount(data.get('total_processed')),
                    'settlement_date': _provider_date(data.get('settlement_date')),
                    'last_synced_at': timezone.now(),
                },
            )
            for provider_transaction in provider_transactions:
                reference = str(provider_transaction.get('reference') or '').strip()
                if not reference:
                    continue
                PaystackPayment.objects.filter(
                    reference=reference,
                    order__product__profile=payout_account.seller,
                    currency=currency,
                    status__in=['success', 'partially_refunded', 'refunded', 'disputed'],
                ).update(settlement=settlement)
        synced += 1
    payout_account.last_synced_at = timezone.now()
    payout_account.save(update_fields=['last_synced_at', 'updated_at'])
    return synced
