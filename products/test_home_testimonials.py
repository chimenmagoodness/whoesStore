from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from products.models import HomeTestimonialSelection, Product, Review, Testimonial
from products.testimonials import get_home_testimonials


class HomeTestimonialSelectionTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='seller', email='seller@example.com', password='pw')
        self.profile = self.seller.profile
        self.product = Product.objects.create(
            profile=self.profile, title='Widget', description='d', price=Decimal('10.00')
        )

    def make_testimonial(self, author, public=True):
        return Testimonial.objects.create(
            profile=self.profile, author_name=author, quote='great platform', is_public=public
        )

    def make_review(self, email, rating=5, approved=True, reported=False):
        return Review.objects.create(
            product=self.product, reviewer_name='Buyer', reviewer_email=email,
            rating=rating, comment='love it', is_approved=approved, is_reported=reported,
        )

    def test_persists_and_is_stable(self):
        self.make_testimonial('A')
        self.make_review('a@example.com')
        first = get_home_testimonials()
        second = get_home_testimonials()
        self.assertEqual([t.pk for t in first[0]], [t.pk for t in second[0]])
        self.assertEqual([r.pk for r in first[1]], [r.pk for r in second[1]])
        self.assertEqual(HomeTestimonialSelection.objects.count(), 1)

    def test_dedupes_by_seller_profile_and_buyer_email(self):
        self.make_testimonial('A')
        self.make_testimonial('B')  # same profile -> only one kept
        self.make_review('dup@example.com')
        self.make_review('DUP@example.com')  # same buyer (case-insensitive) -> one kept
        sellers, buyers = get_home_testimonials(refresh=True)
        self.assertEqual(len(sellers), 1)
        self.assertEqual(len(buyers), 1)

    def test_only_approved_high_rated_unreported_reviews(self):
        self.make_review('ok@example.com', rating=4, approved=True)
        self.make_review('low@example.com', rating=3, approved=True)
        self.make_review('pending@example.com', rating=5, approved=False)
        self.make_review('reported@example.com', rating=5, approved=True, reported=True)
        _, buyers = get_home_testimonials(refresh=True)
        emails = {r.reviewer_email for r in buyers}
        self.assertEqual(emails, {'ok@example.com'})

    def test_refresh_regenerates(self):
        from datetime import timedelta
        from django.utils import timezone
        self.make_testimonial('A')
        get_home_testimonials()
        selection = HomeTestimonialSelection.current()
        selection.refreshed_at = timezone.now() - timedelta(days=1)
        selection.save(update_fields=['refreshed_at'])
        old = HomeTestimonialSelection.current().refreshed_at
        get_home_testimonials(refresh=True)
        self.assertGreater(HomeTestimonialSelection.current().refreshed_at, old)