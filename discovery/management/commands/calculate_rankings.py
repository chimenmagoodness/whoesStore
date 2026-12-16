from django.core.management.base import BaseCommand

from discovery.snapshots import calculate_all


class Command(BaseCommand):
    help = 'Recalculate all ranking snapshots and badges.'

    def add_arguments(self, parser):
        parser.add_argument('--config-version', type=int, default=None)

    def handle(self, *args, **options):
        log = calculate_all()
        self.stdout.write(self.style.SUCCESS(
            f'Rankings calculated: {log.status}, {log.entities_processed} snapshot rows.'
        ))