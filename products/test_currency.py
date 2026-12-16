from decimal import Decimal

from django.test import SimpleTestCase

from .templatetags.currency import local_price, money


class CurrencyFormattingTests(SimpleTestCase):
    def test_money_uses_grouping_and_two_decimal_places(self):
        self.assertEqual(money(Decimal('1234567.8')), '1,234,567.80')

    def test_local_price_formats_amount_and_uppercases_currency(self):
        self.assertEqual(local_price(Decimal('1234567.8'), 'ngn'), 'NGN 1,234,567.80')
