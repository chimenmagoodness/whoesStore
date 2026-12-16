import logging
import time

from django.core.management import call_command
from django.core.management.base import BaseCommand


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Run subscription maintenance periodically.'

    def add_arguments(self, parser):
        parser.add_argument('--interval', type=int, default=3600)

    def handle(self, *args, **options):
        interval = options['interval']
        if interval < 60:
            raise ValueError('The maintenance interval must be at least 60 seconds.')
        self.stdout.write(f'Running subscription maintenance every {interval} seconds.')
        while True:
            try:
                call_command('process_subscriptions')
            except Exception:
                logger.exception('Subscription maintenance run failed; it will retry.')
            time.sleep(interval)
