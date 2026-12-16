from decimal import Decimal
import json
import logging
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode
from django.conf import settings
from django.core.cache import cache
from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)


class PaystackRequestError(ValueError):
    def __init__(self, message, *, status_code=None, error_code=''):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


def paystack_request(path, *, method='GET', payload=None):
    """Make a timed, authenticated Paystack request without logging secrets or bodies."""
    secret = getattr(settings, 'PAYSTACK_SECRET_KEY', '')
    if not secret:
        raise PaystackRequestError('Paystack is not configured.', error_code='missing_credentials')
    body = json.dumps(payload).encode() if payload is not None else None
    base = getattr(settings, 'PAYSTACK_BASE_URL', 'https://api.paystack.co').rstrip('/')
    request = urllib.request.Request(
        f'{base}{path}', data=body, method=method,
        headers={
            'Authorization': f'Bearer {secret}', 'Content-Type': 'application/json',
            'Accept': 'application/json', 'User-Agent': 'Whosestore/1.0 (Django payment integration)',
        },
    )
    attempts = 3 if method.upper() == 'GET' else 1
    result = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode())
            break
        except urllib.error.HTTPError as exc:
            try:
                error_body = json.loads(exc.read().decode())
            except (UnicodeDecodeError, json.JSONDecodeError):
                error_body = {}
            error_code = ''
            provider_message = None
            if isinstance(error_body, dict):
                error_code = str(error_body.get('code') or error_body.get('error_code') or '')[:60]
                provider_message = error_body.get('message') or error_body.get('detail') or error_body.get('title')
            if method.upper() == 'GET' and exc.code in {429, 500, 502, 503, 504} and attempt + 1 < attempts:
                time.sleep(0.25 * (2 ** attempt))
                continue
            provider_message = str(provider_message or 'Paystack rejected the request.')[:500]
            logger.warning('Paystack %s %s rejected with HTTP %s (code=%s)', method, path.split('?', 1)[0], exc.code, error_code or 'unspecified')
            raise PaystackRequestError(provider_message, status_code=exc.code, error_code=error_code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if method.upper() == 'GET' and attempt + 1 < attempts:
                time.sleep(0.25 * (2 ** attempt))
                continue
            logger.warning('Paystack %s %s network request failed (%s)', method, path.split('?', 1)[0], type(exc).__name__)
            raise
        except json.JSONDecodeError as exc:
            raise PaystackRequestError('Paystack returned an unreadable response.', error_code='invalid_response') from exc
    if not isinstance(result, dict) or not result.get('status'):
        provider_message = result.get('message', 'Paystack request was not successful.') if isinstance(result, dict) else 'Paystack returned an invalid response.'
        logger.warning('Paystack %s %s returned an unsuccessful response', method, path.split('?', 1)[0])
        raise PaystackRequestError(str(provider_message)[:500], error_code='provider_rejected')
    return result.get('data', {})


def list_banks(currency, *, country=None, refresh=False):
    params = {'currency': currency.upper()}
    if country:
        params['country'] = country.lower()
    cache_key = f'paystack:banks:{params.get("country", "") or "all"}:{params["currency"]}'
    if refresh:
        cache.delete(cache_key)
    banks = cache.get(cache_key)
    if banks is None:
        result = paystack_request('/bank?' + urlencode(params))
        banks = result if isinstance(result, list) else []
        cache.set(cache_key, banks, 3600)
    return banks


def resolve_bank_account(account_number, bank_code):
    query = urlencode({'account_number': account_number, 'bank_code': bank_code})
    result = paystack_request('/bank/resolve?' + query)
    if not isinstance(result, dict) or not result.get('account_name'):
        raise PaystackRequestError('Paystack did not return a verified account name.', error_code='account_unresolved')
    return result


def create_subaccount(payload):
    return paystack_request('/subaccount', method='POST', payload=payload)


def fetch_subaccount(subaccount_code):
    return paystack_request(f'/subaccount/{quote(str(subaccount_code), safe="")}')


def update_subaccount(subaccount_code, payload):
    return paystack_request(f'/subaccount/{quote(str(subaccount_code), safe="")}', method='PUT', payload=payload)


def set_subaccount_active(subaccount_code, active):
    return update_subaccount(subaccount_code, {'active': bool(active)})


def _fernet():
    key = getattr(settings, 'PAYSTACK_ENCRYPTION_KEY', '')
    if not key:
        raise ValueError('PAYSTACK_ENCRYPTION_KEY is required for payout account storage.')
    return Fernet(key.encode())


def encrypt_account_number(value):
    return _fernet().encrypt(value.encode()).decode()


def decrypt_account_number(value):
    return _fernet().decrypt(value.encode()).decode()


def validate_bank_account(seller, bank_code, account_number):
    if not account_number.isdigit() or not 6 <= len(account_number) <= 20:
        raise ValueError('Enter a valid bank account number.')
    from .models import SellerPayoutAccount
    resolved = resolve_bank_account(account_number, bank_code)
    account_name = (resolved.get('account_name') or '').strip()
    if not account_name:
        raise ValueError('Paystack did not return a verified account name.')
    payout, _ = SellerPayoutAccount.objects.get_or_create(seller=seller, defaults={'bank_code': bank_code})
    payout.bank_code = bank_code
    payout.bank_name = resolved.get('bank_name', '')
    payout.account_number_encrypted = encrypt_account_number(account_number)
    payout.account_number_last4 = account_number[-4:]
    payout.account_name = account_name
    payout.status = 'unverified'
    payout.onboarding_status = 'bank_verified'
    payout.subaccount_status = 'pending_confirmation'
    payout.is_active = False
    payout.is_verified = False
    payout.save(update_fields=[
        'bank_code', 'bank_name', 'account_number_encrypted', 'account_number_last4', 'account_name',
        'status', 'onboarding_status', 'subaccount_status', 'is_active', 'is_verified', 'updated_at',
    ])
    return payout
