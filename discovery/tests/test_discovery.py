from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import UserProfile
from discovery.badge_service import current_badges_for
from discovery.discovery_service import home_products, explore_products, home_stores, explore_stores
from discovery.models import RankingBadge, RankingConfiguration, RankingSnapshot
from discovery.snapshots import calculate_all
from discovery.templatetags.badge_extras import badge_icons, badge_rank_summary, badge_ranks
from products.models import Order, OrderItem, Product, Review


class DiscoveryIntegrationTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='seller', email='seller@example.com', password='pw')
        self.profile = self.seller.profile
        RankingConfiguration.for_type('product')
        RankingConfiguration.for_type('store')

    def make_product(self, title, sponsored=False):
        product = Product.objects.create(
            profile=self.profile, title=title, description='d',
            price=Decimal('10.00'), is_sponsored=sponsored,
        )
        if sponsored:
            self.make_live_campaign(seller=self.profile, product=product)
        return product

    def make_live_campaign(self, *, seller, product=None, store=False):
        from datetime import timedelta

        from django.utils import timezone

        from payments.models import AdCampaign, AdvertisingPackage, AdvertisingPayment, AdvertisingPlacement

        slug = 'store_discovery' if store else 'product_discovery'
        placement, _ = AdvertisingPlacement.objects.get_or_create(
            slug=slug, defaults={'name': slug.title(), 'is_active': True},
        )
        package, _ = AdvertisingPackage.objects.get_or_create(
            name='Discovery test week',
            defaults={'duration_days': 7, 'price': Decimal('1000.00'), 'currency': 'NGN'},
        )
        now = timezone.now()
        campaign = AdCampaign.objects.create(
            seller=seller, placement=placement, package=package, product=product,
            object_type='store' if store else 'product',
            name=f'Live {"store" if store else "product"} campaign',
            pricing_model='fixed', status='approved',
            price_snapshot=Decimal('1000.00'), currency='NGN',
            scheduled_start=now - timedelta(hours=1),
            scheduled_end=now + timedelta(days=7),
            approved_at=now,
        )
        AdvertisingPayment.objects.create(
            campaign=campaign, reference=f'discovery-test-{campaign.pk}',
            amount=Decimal('1000.00'), currency='NGN', status='success',
        )
        return campaign

    def add_review(self, product, rating=5, approved=True):
        return Review.objects.create(
            product=product, reviewer_name='B', reviewer_email='b@example.com',
            rating=rating, comment='x', is_approved=approved,
        )

    def add_purchase(self, product):
        order = Order.objects.create(
            product=product, buyer_email='buyer@example.com', amount_paid=Decimal('10.00'),
            is_paid=True, status='delivered',
        )
        OrderItem.objects.create(order=order, product=product, unit_price=Decimal('10.00'), quantity=1)

    def test_cancelled_orders_excluded_from_score(self):
        p = self.make_product('A')
        order = Order.objects.create(
            product=p, buyer_email='x@example.com', amount_paid=Decimal('10.00'),
            is_paid=True, status='cancelled',
        )
        OrderItem.objects.create(order=order, product=p, unit_price=Decimal('10.00'))
        # No qualifying purchases -> purchase signal is zero (score still valid).
        rows = home_products(limit=50)
        self.assertEqual(len(rows), 1)

    def test_first_five_promoted_then_organic_no_duplicates(self):
        promoted = [self.make_product(f'P{i}', sponsored=True) for i in range(6)]
        organic = [self.make_product(f'O{i}') for i in range(3)]
        for p in promoted + organic:
            self.add_review(p, 5)
        products = home_products(limit=50)
        first_five = products[:5]
        self.assertTrue(all(p.is_promoted for p in first_five))
        ids = [p.pk for p in products]
        self.assertEqual(len(ids), len(set(ids)))  # no duplicates
        # The 6th promoted product is not in the first five.
        self.assertNotIn(promoted[5].pk, [p.pk for p in first_five])

    def test_organic_products_can_rank(self):
        for i in range(3):
            p = self.make_product(f'O{i}')
            self.add_review(p, 5)
            self.add_purchase(p)
        products = home_products(limit=50)
        self.assertTrue(any(not p.is_promoted for p in products))

    def test_sponsored_flag_without_live_campaign_is_not_promoted(self):
        flagged_only = self.make_product('Flag only item')
        flagged_only.is_sponsored = True
        flagged_only.save(update_fields=['is_sponsored'])
        live = self.make_product('Live sponsored item', sponsored=True)
        organic = self.make_product('Organic item')
        by_pk = {p.pk: p for p in home_products(limit=50)}
        self.assertFalse(by_pk[flagged_only.pk].is_promoted)
        self.assertTrue(by_pk[live.pk].is_promoted)
        self.assertFalse(by_pk[organic.pk].is_promoted)

    def test_explore_products_paginates(self):
        for i in range(30):
            self.make_product(f'X{i}')
        page = explore_products(query='', category='', page=1, per_page=24)
        self.assertEqual(len(page.object_list), 24)

    def test_explore_product_card_has_save_button_before_view(self):
        product = self.make_product('Save button product')
        self.client.force_login(self.seller)

        response = self.client.get('/explore/products/')
        self.assertEqual(response.status_code, 200)
        card = response.content.decode()
        save_index = card.index(
            f'action="/products/{product.pk}/bookmark/"',
            card.index(f'href="/product/{product.pk}/"'),
        )
        view_index = card.index('>View <i', save_index)
        self.assertLess(save_index, view_index)

    def test_calculate_all_publishes_snapshots_and_badges(self):
        p = self.make_product('Top')
        for _ in range(6):
            self.add_review(p, 5)
        self.add_purchase(p)
        log = calculate_all()
        self.assertEqual(log.status, 'success')
        self.assertTrue(RankingSnapshot.objects.filter(is_published=True).exists())
        self.assertTrue(
            RankingBadge.objects.filter(
                entity_type='product', entity_id=p.pk,
                badge_type=RankingBadge.BADGE_TOP_RATED, is_current=True,
            ).exists()
        )

    def test_ranking_calculation_creates_one_achievement_notification_for_new_badge(self):
        product = self.make_product('Achieving item')
        for _ in range(6):
            self.add_review(product, 5)
        self.add_purchase(product)

        log = calculate_all()
        self.assertEqual(log.status, 'success')
        notifications = self.seller.notifications.filter(kind='achievement')
        self.assertGreaterEqual(notifications.count(), 1)

        unread_after_first = notifications.filter(is_read=False).count()
        calculate_all()
        self.assertEqual(
            notifications.filter(is_read=False).count(),
            unread_after_first,
        )

    def test_top100_badge_contains_published_position_and_category_name(self):
        product = self.make_product('Fashion item')
        product.category = 'fashion_apparel'
        product.save(update_fields=['category'])
        RankingSnapshot.objects.create(
            entity_type=RankingSnapshot.ENTITY_PRODUCT,
            entity_id=product.pk,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key=product.category,
            period=RankingSnapshot.PERIOD_ALL,
            position=7,
            is_published=True,
        )
        RankingBadge.objects.create(
            entity_type=RankingSnapshot.ENTITY_PRODUCT,
            entity_id=product.pk,
            badge_type=RankingBadge.BADGE_TOP100,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key=product.category,
        )

        badges = current_badges_for('product', [product.pk])[product.pk]
        self.assertEqual(badges[0]['rank'], 7)
        rank_badges = badge_ranks(badges)
        self.assertEqual(rank_badges[0]['rank'], 7)
        self.assertEqual(rank_badges[0]['caption'], 'Fashion & Apparel')
        self.assertEqual(rank_badges[0]['tip'], '#7 in Top 100 in Fashion & Apparel')

        response = self.client.get('/explore/products/')
        self.assertContains(response, '#7')
        self.assertContains(response, 'in Top 100')
        self.assertContains(response, 'in Fashion &amp; Apparel')
        self.assertContains(response, 'text-slate-900')
        self.assertContains(response, 'href="#lh-b-top100_category"')
        self.assertNotContains(response, 'T100')

        detail_response = self.client.get(f'/product/{product.pk}/')
        self.assertContains(detail_response, 'Achievements')
        self.assertContains(detail_response, 'Top 100')
        self.assertContains(detail_response, 'Fashion &amp; Apparel')
        self.assertContains(detail_response, 'href="#lh-b-top100_category"')

    def test_badge_and_rank_summaries_show_three_then_overflow_count(self):
        badges = [
            {'type': 'top100', 'scope': 'category', 'scope_key': category, 'rank': rank}
            for category, rank in (
                ('fashion_apparel', 3),
                ('jewelry_accessories', 5),
                ('beauty_personal_care', 7),
                ('home_living', 9),
                ('electronics_gadgets', 12),
            )
        ]

        badge_circles = badge_icons(badges, 3)
        self.assertEqual([badge['rank'] for badge in badge_circles[:3]], [3, 5, 7])
        self.assertEqual(badge_circles[-1]['overflow'], 2)

        summary = badge_rank_summary(badges)
        self.assertEqual([rank['rank'] for rank in summary['ranks']], [3, 5, 7])
        self.assertEqual(summary['remaining_ranks'], 2)
        self.assertEqual(len(summary['scopes']), 3)
        self.assertEqual(summary['remaining_scopes'], 2)

        regional_badges = [
            {'type': 'top100', 'scope': 'global', 'rank': 1},
            {'type': 'top100', 'scope': 'africa', 'rank': 2},
        ]
        self.assertEqual(
            [rank['caption'] for rank in badge_ranks(regional_badges)],
            ['Global', 'Africa'],
        )

    def test_badge_icons_use_a_distinct_sprite_for_each_badge_type(self):
        badge_types = [
            'top100',
            'top_rated',
            'trending',
            'rising',
            'best_seller',
            'most_loved',
            'customer_choice',
        ]
        icons = badge_icons([{'badge_type': badge_type} for badge_type in badge_types], 7)

        self.assertEqual({icon['kind'] for icon in icons}, set(badge_types))
        self.assertEqual(len(icons), len(badge_types))

    def test_store_first_five_promoted_then_organic_no_duplicates(self):
        s1 = User.objects.create_user(username='s1', email='s1@example.com', password='pw').profile
        s2 = User.objects.create_user(username='s2', email='s2@example.com', password='pw').profile
        self.make_live_campaign(seller=s1, store=True)
        self.make_live_campaign(seller=s2, store=True)
        promoted_ids = {s1.pk, s2.pk}
        stores = home_stores(limit=50)
        ids = [s.pk for s in stores]
        self.assertEqual(len(ids), len(set(ids)))  # no duplicates
        # Promoted stores must appear before any organic store.
        promoted_positions = [i for i, s in enumerate(stores) if s.pk in promoted_ids]
        organic_positions = [i for i, s in enumerate(stores) if s.pk not in promoted_ids]
        if promoted_positions and organic_positions:
            self.assertTrue(max(promoted_positions) < min(organic_positions))
        # is_promoted flag correct on promoted slots.
        for s in stores[:5]:
            self.assertEqual(s.is_promoted, s.pk in promoted_ids)

    def test_explore_stores_paginates(self):
        for i in range(5):
            u = User.objects.create_user(username=f'sstore{i}', email=f's{i}@example.com', password='pw')
            u.profile.save()
        page = explore_stores(query='', page=1, per_page=24)
        self.assertGreaterEqual(page.paginator.count, 5)

    def test_store_top_rated_badge(self):
        p = self.make_product('RatedStoreProd')
        for _ in range(6):
            self.add_review(p, 5)
        self.add_purchase(p)
        calculate_all()
        self.assertTrue(
            RankingBadge.objects.filter(
                entity_type='store', entity_id=self.profile.pk,
                badge_type=RankingBadge.BADGE_TOP_RATED, is_current=True,
            ).exists()
        )

    def test_rankings_page_renders(self):
        p = self.make_product('Ranked')
        self.add_review(p, 5)
        calculate_all()
        response = self.client.get('/rankings/')
        self.assertEqual(response.status_code, 200)