from decimal import Decimal
import urllib.error

from django.db import transaction
from django.utils import timezone

from .models import (
    CommissionSettings,
    SellerPayoutAccount,
    SellerPayoutAccountHistory,
    SubaccountCreationAttempt,
)
from .paystack import (
    PaystackRequestError,
    create_subaccount,
    decrypt_account_number,
    fetch_subaccount,
    resolve_bank_account,
    set_subaccount_active,
    update_subaccount,
)


PAYSTACK_MARKETS = {
    'NG': {'name': 'Nigeria', 'currency': 'NGN', 'api_country': 'nigeria'},
    'GH': {'name': 'Ghana', 'currency': 'GHS', 'api_country': 'ghana'},
    'KE': {'name': 'Kenya', 'currency': 'KES', 'api_country': 'kenya'},
    'ZA': {'name': 'South Africa', 'currency': 'ZAR', 'api_country': 'south africa'},
}


def enabled_markets(config=None):
    config = config or CommissionSettings.current()
    currencies = {value.strip().upper() for value in config.supported_currencies.split(',') if value.strip()}
    countries = {value.strip().upper() for value in config.supported_countries.split(',') if value.strip()}
    return {code: data for code, data in PAYSTACK_MARKETS.items() if code in countries and data['currency'] in currencies}


def record_payout_history(account, actor, action, *, reason='', old=None, new=None, metadata=None):
    old = old or {}
    new = new or {}
    return SellerPayoutAccountHistory.objects.create(
        payout_account=account, actor=actor, action=action, reason=reason[:500],
        old_bank_code=old.get('bank_code', ''), old_bank_name=old.get('bank_name', ''),
        old_account_last4=old.get('account_number_last4', ''), old_subaccount_code=old.get('subaccount_code', ''),
        new_bank_code=new.get('bank_code', ''), new_bank_name=new.get('bank_name', ''),
        new_account_last4=new.get('account_number_last4', ''), new_subaccount_code=new.get('subaccount_code', ''),
        metadata=metadata or {},
    )


def _is_uncertain_network_error(exc):
    reason = getattr(exc, 'reason', None)
    return isinstance(exc, (TimeoutError, urllib.error.URLError)) or isinstance(reason, (TimeoutError,))


def create_seller_subaccount(account, *, actor=None):
    """Create one provider subaccount; never retry an outcome that may have succeeded."""
    with transaction.atomic():
        locked = SellerPayoutAccount.objects.select_for_update().get(pk=account.pk)
        if locked.subaccount_code:
            if locked.payment_ready:
                return None
            raise ValueError('A provider subaccount already exists. Use administrator reconciliation instead of creating another.')
        if locked.creation_attempts.filter(status__in=['pending', 'uncertain']).exists():
            raise ValueError('A previous Paystack creation may still have succeeded. Administrator reconciliation is required before retrying.')
        attempt = SubaccountCreationAttempt.objects.create(payout_account=locked)
        locked.onboarding_status = 'subaccount_creation_pending'
        locked.subaccount_status = 'creation_pending'
        locked.save(update_fields=['onboarding_status', 'subaccount_status', 'updated_at'])

    try:
        number = decrypt_account_number(locked.account_number_encrypted)
        default_commission = CommissionSettings.current().commission_percent
        locked.percentage_charge = default_commission
        locked.save(update_fields=['percentage_charge', 'updated_at'])
        resolved = resolve_bank_account(number, locked.bank_code)
        resolved_name = (resolved.get('account_name') or '').strip()
        if not resolved_name or resolved_name.casefold() != locked.account_name.strip().casefold():
            raise PaystackRequestError('The resolved account name changed. Resolve the account again before creating a subaccount.', error_code='account_name_changed')
        payload = {
            'business_name': locked.business_name.strip(),
            'settlement_bank': locked.bank_code,
            'account_number': number,
            # Per-order commission uses transaction_charge at initialization; this value is only the provider fallback.
            'percentage_charge': float(locked.percentage_charge),
            'description': f'Whosestore seller @{locked.seller.username_slug}',
            'metadata': {'whosestore_request_reference': str(attempt.request_reference), 'whosestore_seller_id': locked.seller_id},
        }
        if locked.contact_email:
            payload['primary_contact_email'] = locked.contact_email
        if locked.contact_name:
            payload['primary_contact_name'] = locked.contact_name
        if locked.contact_phone:
            payload['primary_contact_phone'] = locked.contact_phone
        provider_data = create_subaccount(payload)
        code = str(provider_data.get('subaccount_code') or '').strip()
        provider_id = provider_data.get('id')
        if not code or not str(provider_id or '').isdigit():
            raise PaystackRequestError('Paystack returned an incomplete subaccount record. Administrator reconciliation is required.', error_code='incomplete_subaccount_response')
    except Exception as exc:
        uncertain = _is_uncertain_network_error(exc) or isinstance(exc, PaystackRequestError) and exc.status_code is None and exc.error_code not in {'account_name_changed', 'provider_rejected'}
        with transaction.atomic():
            attempt.status = 'uncertain' if uncertain else 'failed'
            attempt.safe_error_code = getattr(exc, 'error_code', '')[:60]
            attempt.safe_error_message = str(exc)[:500]
            attempt.provider_http_status = getattr(exc, 'status_code', None)
            attempt.completed_at = timezone.now()
            attempt.save(update_fields=['status', 'safe_error_code', 'safe_error_message', 'provider_http_status', 'completed_at'])
            locked.refresh_from_db()
            locked.onboarding_status = 'admin_review' if uncertain else ('admin_review' if getattr(exc, 'error_code', '') == 'account_name_changed' else 'failed')
            locked.subaccount_status = 'uncertain' if uncertain else 'failed'
            locked.save(update_fields=['onboarding_status', 'subaccount_status', 'updated_at'])
            record_payout_history(locked, actor, 'subaccount_creation_uncertain' if uncertain else 'subaccount_creation_failed', reason=str(exc)[:500])
        raise

    provider_active = provider_data.get('active') is True or provider_data.get('active') == 1
    with transaction.atomic():
        locked.refresh_from_db()
        locked.subaccount_code = code
        locked.paystack_subaccount_id = int(provider_id)
        locked.business_name = provider_data.get('business_name') or locked.business_name
        locked.account_name = provider_data.get('account_name') or locked.account_name
        locked.bank_name = provider_data.get('settlement_bank') or locked.bank_name
        locked.percentage_charge = Decimal(str(provider_data.get('percentage_charge', locked.percentage_charge)))
        locked.provider_status = 'active' if provider_active else 'inactive'
        locked.subaccount_status = 'active' if provider_active else 'inactive'
        locked.is_verified = True
        locked.verified_at = timezone.now()
        locked.is_active = provider_active
        locked.onboarding_status = 'active' if provider_active else 'admin_review'
        locked.status = 'verified'
        locked.subaccount_created_at = timezone.now()
        locked.last_synced_at = timezone.now()
        locked.save(update_fields=[
            'subaccount_code', 'paystack_subaccount_id', 'business_name', 'account_name', 'bank_name',
            'percentage_charge', 'provider_status', 'subaccount_status', 'is_verified', 'verified_at',
            'is_active', 'onboarding_status', 'status', 'subaccount_created_at', 'last_synced_at', 'updated_at',
        ])
        attempt.status = 'succeeded'
        attempt.provider_http_status = 200
        attempt.completed_at = timezone.now()
        attempt.save(update_fields=['status', 'provider_http_status', 'completed_at'])
        record_payout_history(locked, actor, 'subaccount_created', new={
            'bank_code': locked.bank_code, 'bank_name': locked.bank_name,
            'account_number_last4': locked.account_number_last4, 'subaccount_code': code,
        }, metadata={'provider_id': int(provider_id), 'provider_status': locked.provider_status})
    return attempt


def reconcile_subaccount_creation(account, subaccount_code, *, actor):
    """Attach a provider subaccount only after its returned bank details match the seller's verified details."""
    provider_data = fetch_subaccount(subaccount_code)
    expected_number = decrypt_account_number(account.account_number_encrypted)
    returned_number = str(provider_data.get('account_number') or '')
    if not returned_number or returned_number != expected_number or str(provider_data.get('subaccount_code')) != subaccount_code:
        raise ValueError('That Paystack subaccount does not match the seller’s verified receiving account.')
    if str(provider_data.get('settlement_bank') or '').casefold() != account.bank_name.casefold() and str(provider_data.get('bank') or '') != account.bank_code:
        raise ValueError('The Paystack subaccount bank does not match the seller’s verified bank.')
    with transaction.atomic():
        locked = SellerPayoutAccount.objects.select_for_update().get(pk=account.pk)
        locked.subaccount_code = subaccount_code
        locked.paystack_subaccount_id = int(provider_data['id']) if str(provider_data.get('id', '')).isdigit() else None
        active = provider_data.get('active') is True or provider_data.get('active') == 1
        locked.provider_status = 'active' if active else 'inactive'
        locked.subaccount_status = locked.provider_status
        locked.is_active = active
        locked.is_verified = True
        locked.status = 'verified'
        locked.onboarding_status = 'active' if active else 'admin_review'
        locked.percentage_charge = Decimal(str(provider_data.get('percentage_charge', locked.percentage_charge)))
        locked.last_synced_at = timezone.now()
        locked.save()
        account.creation_attempts.filter(status__in=['pending', 'uncertain']).update(status='reconciled', completed_at=timezone.now())
        record_payout_history(locked, actor, 'subaccount_reconciled', new={
            'bank_code': locked.bank_code, 'bank_name': locked.bank_name,
            'account_number_last4': locked.account_number_last4, 'subaccount_code': subaccount_code,
        })
    return locked


def apply_bank_change(change, *, actor):
    account = change.payout_account
    number = decrypt_account_number(change.account_number_encrypted)
    resolved = resolve_bank_account(number, change.bank_code)
    if (resolved.get('account_name') or '').strip().casefold() != change.resolved_account_name.strip().casefold():
        raise ValueError('The resolved account name changed. Ask the seller to verify the new account again.')
    old = {
        'bank_code': account.bank_code, 'bank_name': account.bank_name,
        'account_number_last4': account.account_number_last4, 'subaccount_code': account.subaccount_code,
    }
    payload = {
        'bank_code': change.bank_code,
        'account_number': number,
        'business_name': account.business_name,
    }
    updated = update_subaccount(account.subaccount_code, payload)
    if str(updated.get('subaccount_code') or account.subaccount_code) != account.subaccount_code:
        raise ValueError('Paystack returned an unexpected subaccount code; the update needs administrator reconciliation.')
    with transaction.atomic():
        locked = SellerPayoutAccount.objects.select_for_update().get(pk=account.pk)
        locked.bank_code = change.bank_code
        locked.bank_name = change.bank_name
        locked.account_number_encrypted = change.account_number_encrypted
        locked.account_number_last4 = change.account_number_last4
        locked.account_name = change.resolved_account_name
        locked.status = 'verified'
        locked.is_verified = True
        locked.verified_at = timezone.now()
        locked.provider_status = 'active' if updated.get('active', True) else 'inactive'
        locked.is_active = locked.provider_status == 'active'
        locked.onboarding_status = 'active' if locked.is_active else 'admin_review'
        locked.subaccount_status = locked.provider_status
        locked.last_synced_at = timezone.now()
        locked.save()
        change.status = 'applied'
        change.reviewed_by = actor
        change.reviewed_at = timezone.now()
        change.applied_at = timezone.now()
        change.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'applied_at'])
        record_payout_history(locked, actor, 'bank_change_applied', reason=change.review_reason, old=old, new={
            'bank_code': locked.bank_code, 'bank_name': locked.bank_name,
            'account_number_last4': locked.account_number_last4, 'subaccount_code': locked.subaccount_code,
        }, metadata={'change_request_id': change.pk})
    return locked


def set_account_active(account, active, *, actor, reason=''):
    if active and not account.subaccount_code:
        raise ValueError('Cannot activate a seller account without a Paystack subaccount.')
    old_status = account.provider_status
    if not active:
        # Fail closed locally before the provider update; new checkouts stop even if Paystack is unavailable.
        account.is_active = False
        account.provider_status = 'suspending'
        account.subaccount_status = 'suspending'
        account.onboarding_status = 'suspended'
        account.status = 'suspended'
        account.save(update_fields=['is_active', 'provider_status', 'subaccount_status', 'onboarding_status', 'status', 'updated_at'])
    try:
        provider = set_subaccount_active(account.subaccount_code, active) if account.subaccount_code else {}
    except Exception as exc:
        if not active:
            record_payout_history(account, actor, 'local_subaccount_suspension', reason=reason, metadata={'provider_sync_error': str(exc)[:300]})
        raise
    if active and provider.get('active') is not True and provider.get('active') != 1:
        raise ValueError('Paystack did not confirm that the subaccount is active.')
    account.is_active = bool(active)
    account.provider_status = 'active' if active else 'inactive'
    account.subaccount_status = account.provider_status
    account.status = 'verified' if active else 'suspended'
    account.onboarding_status = 'active' if active else 'suspended'
    account.last_synced_at = timezone.now()
    account.save(update_fields=['is_active', 'provider_status', 'subaccount_status', 'status', 'onboarding_status', 'last_synced_at', 'updated_at'])
    record_payout_history(account, actor, 'subaccount_activated' if active else 'subaccount_suspended', reason=reason, metadata={'provider_status': {'from': old_status, 'to': account.provider_status}})
    return account

