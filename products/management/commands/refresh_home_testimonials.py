from django.core.management.base import BaseCommand

from products.testimonials import get_home_testimonials


class Command(BaseCommand):
    help = 'Regenerate the randomized home-page testimonial selection.'

    def handle(self, *args, **options):
        sellers, buyers = get_home_testimonials(refresh=True)
        self.stdout.write(self.style.SUCCESS(
            f'Refreshed home testimonials: {len(sellers)} seller(s), {len(buyers)} buyer(s).'
        ))