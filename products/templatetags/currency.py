from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def money(amount):
    try:
        return f'{Decimal(str(amount)):,.2f}'
    except (InvalidOperation, TypeError, ValueError):
        return '0.00'


@register.filter
def local_price(amount, currency):
    return f'{(currency or "").upper()} {money(amount)}'.strip()
