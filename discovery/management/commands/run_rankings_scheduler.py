import time

from django.core.management.base import BaseCommand

from discovery.snapshots import calculate_all


class Command(BaseCommand):
    help = 'Long-running loop that recalculates rankings on an interval.'

    def add_arguments(self, parser):
        parser.add_argument('--interval', type=int, default=3600)

    def handle(self, *args, **options):
        interval = max(60, options['interval'])
        self.stdout.write(f'Rankings scheduler started (interval={interval}s).')
        while True:
            try:
                calculate_all()
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f'Ranking calculation failed: {exc}')
            time.sleep(interval)