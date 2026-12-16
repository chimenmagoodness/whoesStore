from django.core.management.base import BaseCommand

from payments.subscriptions import process_subscription_maintenance


class Command(BaseCommand):
    help = 'Send subscription renewal reminders and process grace-period expiry.'

    def handle(self, *args, **options):
        totals = process_subscription_maintenance()
        self.stdout.write(
            self.style.SUCCESS(
                'Processed {processed} subscriptions; sent {reminders} reminders; '
                'started {grace_started} grace periods; expired {expired}; '
                '{errors} errors.'.format(**totals)
            )
        )
        if totals['errors']:
            raise RuntimeError(f"Subscription maintenance had {totals['errors']} error(s).")
