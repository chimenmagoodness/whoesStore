from django.core.management.base import BaseCommand, CommandError

from payments.models import SellerPayoutAccount
from payments.settlements import sync_seller_settlements


class Command(BaseCommand):
    help = 'Synchronize recent Paystack settlements for active seller subaccounts.'

    def add_arguments(self, parser):
        parser.add_argument('--account-id', type=int, help='Sync one Whosestore payout-account ID.')
        parser.add_argument('--limit', type=int, default=100, help='Maximum number of seller accounts to process.')
        parser.add_argument('--max-settlements', type=int, default=25, help='Recent settlement records per seller account.')

    def handle(self, *args, **options):
        accounts = SellerPayoutAccount.objects.filter(
            paystack_subaccount_id__isnull=False,
            subaccount_code__gt='',
        ).order_by('pk')
        if options['account_id']:
            accounts = accounts.filter(pk=options['account_id'])
        accounts = accounts[:max(1, min(options['limit'], 1000))]
        succeeded = 0
        failures = []
        for account in accounts:
            try:
                count = sync_seller_settlements(account, max_settlements=max(1, min(options['max_settlements'], 100)))
                self.stdout.write(self.style.SUCCESS(f'Account {account.pk}: synchronized {count} settlement(s).'))
                succeeded += 1
            except Exception as exc:
                failures.append((account.pk, str(exc)[:300]))
                self.stderr.write(self.style.ERROR(f'Account {account.pk}: {str(exc)[:300]}'))
        self.stdout.write(f'Finished: {succeeded} seller account(s) synchronized; {len(failures)} failed.')
        if failures and options['account_id']:
            raise CommandError(f'Settlement sync failed for account {options["account_id"]}.')
