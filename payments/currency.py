from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings


SUPPORTED_CURRENCIES = {'NGN', 'GHS', 'KES', 'ZAR'}


class CurrencyRateUnavailable(Exception):
    pass


def convert_usd_amount(amount, currency):
    currency = currency.upper()
    amount = Decimal(str(amount))
    if currency == 'USD':
        rate = Decimal('1')
    elif currency in SUPPORTED_CURRENCIES:
        configured_rate = getattr(settings, f'USD_TO_{currency}_RATE', '')
        if not configured_rate:
            raise CurrencyRateUnavailable(
                f'A verified USD-to-{currency} transaction rate has not been configured.'
            )
        try:
            rate = Decimal(str(configured_rate))
        except InvalidOperation as exc:
            raise CurrencyRateUnavailable('The configured exchange rate is invalid.') from exc
        if not rate.is_finite() or rate <= 0:
            raise CurrencyRateUnavailable('The configured exchange rate must be positive.')
    else:
        raise CurrencyRateUnavailable('Currency conversion is not supported for this store currency.')
    return (amount * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
