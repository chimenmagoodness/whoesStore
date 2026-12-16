from django.db import migrations


def normalize_legacy_subaccount_markets(apps, schema_editor):
    payout_model = apps.get_model('payments', 'SellerPayoutAccount')
    market_for_currency = {'NGN': 'NG', 'GHS': 'GH', 'KES': 'KE', 'ZAR': 'ZA'}
    accounts = payout_model.objects.filter(status='verified', subaccount_status='active').exclude(subaccount_code='')
    for account in accounts.iterator():
        currency = (account.currency or '').upper()
        if currency not in market_for_currency:
            currency = 'NGN'
        country = market_for_currency[currency]
        if account.currency != currency or account.country_code != country:
            account.currency = currency
            account.country_code = country
            account.save(update_fields=['currency', 'country_code'])


class Migration(migrations.Migration):

    dependencies = [('payments', '0018_paystacksettlement_paystackpayment_settlement_and_more')]

    operations = [migrations.RunPython(normalize_legacy_subaccount_markets, migrations.RunPython.noop)]
