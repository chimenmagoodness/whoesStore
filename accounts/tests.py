from unittest.mock import patch
from decimal import Decimal
from datetime import timedelta
import hashlib
import hmac
import json

from django.contrib.auth.models import User
from django.core import mail
from django.http import QueryDict
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

from accounts.forms import ProfileEditForm
from accounts.models import PlatformSettings
from chat.models import ChatMessage, Conversation, DeliveryZone
from discovery.models import RankingBadge, RankingSnapshot
from links.models import Link, LinkClick
from payments.models import (
    AdCampaign, AdvertisingPackage, AdvertisingPayment, AdvertisingPlacement,
    Subscription, SubscriptionInvoice, SubscriptionPlan,
)
from products.models import Order, Product, ProductBookmark


class AccountEntitlementTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='creator', email='old@example.com', password='test-password')
        self.profile = self.user.profile
        self.client.force_login(self.user)

    def make_product(self, title):
        return Product.objects.create(profile=self.profile, title=title, description='Test product')

    def test_seller_dashboard_chart_supports_revenue_orders_customers_and_clicks(self):
        product = self.make_product('Chart item')
        Order.objects.create(
            product=product,
            buyer_email='buyer@example.com',
            buyer_name='Buyer',
            amount_paid=Decimal('2500.00'),
            currency='NGN',
            is_paid=True,
        )
        link = Link.objects.create(profile=self.profile, title='Portfolio', url='https://example.com')
        LinkClick.objects.create(link=link)

        dashboard = self.client.get(reverse('dashboard'))
        chart_response = self.client.get(reverse('chart_data'), {'period': '14d'})

        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, 'value="bar"')
        self.assertContains(dashboard, 'value="doughnut"')
        for chart_type in ('area', 'pie'):
            self.assertContains(dashboard, f'value="{chart_type}"')
        for chart_type in ('candlestick', 'gantt', 'treemap', 'funnel'):
            self.assertNotContains(dashboard, f'value="{chart_type}"')
        self.assertEqual(chart_response.status_code, 200)
        chart_data = chart_response.json()
        self.assertEqual(sum(chart_data['orders']), 1)
        self.assertEqual(sum(chart_data['clicks']), 1)
        self.assertNotIn('candles', chart_data)
        self.assertNotIn('campaigns', chart_data)
        self.assertNotIn('products', chart_data)
        self.assertNotIn('funnel', chart_data)

    def test_free_product_limit_blocks_create_endpoint(self):
        for index in range(self.profile.FREE_PRODUCT_LIMIT):
            self.make_product(f'Product {index}')
        response = self.client.post(reverse('add_product'), {})
        self.assertRedirects(response, reverse('manage_products'))
        self.assertEqual(self.profile.products.count(), self.profile.FREE_PRODUCT_LIMIT)

    def test_free_link_limit_blocks_create_endpoint(self):
        Link.objects.create(profile=self.profile, title='First', url='https://example.com')
        response = self.client.post(reverse('add_link'), {
            'title': 'Second', 'url': 'https://example.org', 'icon': 'link',
        })
        self.assertRedirects(response, reverse('manage_links'))
        self.assertEqual(self.profile.links.count(), 1)

    def test_free_message_allowance_blocks_buyer_message(self):
        conversation = Conversation.objects.create(
            seller=self.profile, buyer_name='Buyer', buyer_email='buyer@example.com',
        )
        for index in range(self.profile.FREE_MESSAGE_LIMIT):
            ChatMessage.objects.create(
                conversation=conversation, sender_type='buyer', sender_name='Buyer', content=f'Message {index}',
            )
        self.assertEqual(self.profile.message_count_in_current_window(), 50)
        response = self.client.post(reverse('buyer_send_message', args=[conversation.buyer_token]), {'content': 'Over limit'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(conversation.messages.count(), 50)

    def test_delivery_zone_form_has_dependent_location_dropdowns(self):
        response = self.client.get(reverse('ai_assistant_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="dz-country"')
        self.assertContains(response, 'id="dz-state"')
        self.assertContains(response, 'id="dz-city"')
        self.assertContains(response, 'Nigeria')

    def test_delivery_zone_accepts_and_rejects_location_matches(self):
        valid = self.client.post(reverse('ai_delivery_zone_add'), {
            'location_name': 'Lagos metro',
            'country': 'Nigeria',
            'state': 'Lagos',
            'city': 'Lekki',
            'delivery_days_estimate': '3',
        })
        self.assertRedirects(valid, reverse('ai_assistant_settings'))
        self.assertTrue(DeliveryZone.objects.filter(
            seller=self.profile,
            country='Nigeria',
            state='Lagos',
            city='Lekki',
        ).exists())

        mismatch = self.client.post(reverse('ai_delivery_zone_add'), {
            'location_name': 'Invalid mismatch',
            'country': 'Ghana',
            'state': 'Lagos',
            'city': 'Lekki',
            'delivery_days_estimate': '3',
        })
        self.assertRedirects(mismatch, reverse('ai_assistant_settings'))
        self.assertFalse(DeliveryZone.objects.filter(location_name='Invalid mismatch').exists())

    def test_seller_achievements_page_shows_badges_and_clears_achievement_count(self):
        RankingSnapshot.objects.create(
            entity_type=RankingSnapshot.ENTITY_STORE,
            entity_id=self.profile.pk,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key='beauty_personal_care',
            period=RankingSnapshot.PERIOD_ALL,
            position=7,
            is_published=True,
        )
        RankingBadge.objects.create(
            entity_type=RankingSnapshot.ENTITY_STORE,
            entity_id=self.profile.pk,
            badge_type=RankingBadge.BADGE_TOP100,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key='beauty_personal_care',
            is_current=True,
        )
        notification = self.user.notifications.create(
            title='Store #7 in Top 100',
            body='achievement:store:' + str(self.profile.pk) + ':top100:category:beauty_personal_care',
            target_url='/dashboard/achievements/',
            kind='achievement',
        )

        response = self.client.get(reverse('seller_achievements'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Congratulations')
        self.assertContains(response, 'Top 100')
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)

    def test_shared_badge_page_uses_live_badge_and_rejects_missing_badge(self):
        RankingSnapshot.objects.create(
            entity_type=RankingSnapshot.ENTITY_STORE,
            entity_id=self.profile.pk,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key='beauty_personal_care',
            period=RankingSnapshot.PERIOD_ALL,
            position=7,
            is_published=True,
        )
        RankingBadge.objects.create(
            entity_type=RankingSnapshot.ENTITY_STORE,
            entity_id=self.profile.pk,
            badge_type=RankingBadge.BADGE_TOP100,
            scope=RankingSnapshot.SCOPE_CATEGORY,
            scope_key='beauty_personal_care',
            is_current=True,
        )

        share_url = reverse('public_shared_badge', args=[
            'store', self.profile.pk, RankingBadge.BADGE_TOP100,
            RankingSnapshot.SCOPE_CATEGORY, 'beauty_personal_care',
        ])
        response = self.client.get(share_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Top 100')
        self.assertContains(response, 'Share this badge')
        self.assertContains(response, 'id="share-earned-badge"')
        self.assertContains(response, 'navigator.share')

        missing_url = reverse('public_shared_badge', args=[
            'store', self.profile.pk, RankingBadge.BADGE_RISING,
            'global', 'none',
        ])
        missing_response = self.client.get(missing_url)
        self.assertEqual(missing_response.status_code, 404)

    def test_free_account_cannot_select_paid_theme(self):
        response = self.client.post(reverse('account_settings'), {
            'action': 'settings', 'email': self.user.email, 'theme': 'midnight',
        })
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.theme, 'honey')
        self.assertContains(response, 'Upgrade to Creator Plus')

    def test_paid_account_can_select_theme_and_change_email(self):
        self.profile.subscription_status = 'active'
        self.profile.save(update_fields=['subscription_status'])
        response = self.client.post(reverse('account_settings'), {
            'action': 'settings', 'email': 'new@example.com', 'theme': 'forest',
        })
        self.assertRedirects(response, reverse('account_settings'))
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.email, 'new@example.com')
        self.assertEqual(self.profile.theme, 'forest')

    def test_theme_names_and_dashboard_apply_dark_palette_with_light_text(self):
        self.profile.subscription_status = 'active'
        self.profile.theme = 'charcoal'
        self.profile.save(update_fields=['subscription_status', 'theme'])
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'bg-neutral-950 text-neutral-100')
        settings_response = self.client.get(reverse('account_settings'))
        for theme in ('Forest', 'Rose', 'Lavender', 'Charcoal'):
            self.assertContains(settings_response, theme)

    def test_public_profile_dark_theme_has_light_text(self):
        self.profile.subscription_status = 'active'
        self.profile.theme = 'midnight'
        self.profile.save(update_fields=['subscription_status', 'theme'])
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'bg-slate-900')
        self.assertContains(response, 'text-slate-100')
        self.assertNotContains(response, 'Creator workspace')
        self.assertNotContains(response, 'type="button" data-notification-toggle')
        self.assertNotContains(response, 'action="/logout/"')

    def test_public_profile_is_open_to_anonymous_visitors_but_dashboard_is_not(self):
        anonymous_client = Client()
        public_response = anonymous_client.get(
            reverse('public_profile', args=[self.profile.username_slug])
        )
        dashboard_response = anonymous_client.get(reverse('dashboard'))

        self.assertEqual(public_response.status_code, 200)
        self.assertTrue(public_response.context['public_profile_page'])
        self.assertContains(public_response, self.profile.username_slug)
        self.assertNotContains(public_response, 'Creator workspace')
        self.assertNotContains(public_response, 'type="button" data-notification-toggle')
        self.assertNotContains(public_response, 'id="header-notification-popover"')
        self.assertNotContains(public_response, 'action="/logout/"')
        self.assertRedirects(
            dashboard_response,
            f'{reverse("login")}?next={reverse("dashboard")}',
        )

    def test_public_store_back_button_uses_safe_same_host_referrer(self):
        response = self.client.get(
            reverse('public_profile', args=[self.profile.username_slug]),
            HTTP_REFERER='http://testserver/explore/products/?q=books',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['back_url'], 'http://testserver/explore/products/?q=books')
        self.assertContains(response, 'Back')
        self.assertContains(response, 'lg:grid-cols-[minmax(0,2fr)_minmax(280px,1fr)]')
        self.assertContains(response, 'lg:sticky')

    def test_public_store_back_button_rejects_external_referrer(self):
        response = self.client.get(
            reverse('public_profile', args=[self.profile.username_slug]),
            HTTP_REFERER='https://malicious.example/collect',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['back_url'], reverse('explore_stores'))

    def test_public_store_sidebar_ignores_seller_controlled_sponsored_flags(self):
        featured = User.objects.create_user(username='featured-store', password='test-password').profile
        featured.is_sponsored = True
        featured.save(update_fields=['is_sponsored'])
        self.profile.is_sponsored = True
        self.profile.save(update_fields=['is_sponsored'])

        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['featured_store_campaigns']), [])
        self.assertNotContains(response, 'Featured Stores')
        self.assertNotContains(response, '@featured-store')

    def test_public_store_sponsor_card_shows_all_live_sponsored_products(self):
        placement_slugs = ['storefront', 'homepage', 'product_discovery', 'product_search']
        placements = {}
        for slug in placement_slugs:
            placements[slug], _ = AdvertisingPlacement.objects.update_or_create(
                slug=slug,
                defaults={'name': slug.replace('_', ' ').title(), 'is_active': True},
            )
        package = AdvertisingPackage.objects.create(
            name='Storefront week', duration_days=7, price=Decimal('1000'), currency='NGN',
        )
        now = timezone.now()
        campaigns = []
        for index in range(4):
            seller = (
                self.profile
                if index == 0
                else User.objects.create_user(
                    username=f'sponsored-seller-{index}', password='test-password',
                ).profile
            )
            product = Product.objects.create(
                profile=seller,
                title=f'Sponsored product {index}',
                description='Live sponsored product',
            )
            campaign = AdCampaign.objects.create(
                seller=seller,
                placement=placements[placement_slugs[index]],
                package=package,
                product=product,
                object_type=AdCampaign.OBJECT_PRODUCT,
                name=f'Campaign {index}',
                status='approved',
                price_snapshot=package.price,
                currency=package.currency,
                scheduled_start=now - timedelta(minutes=1),
                scheduled_end=now + timedelta(days=6),
                approved_at=now,
            )
            AdvertisingPayment.objects.create(
                campaign=campaign,
                reference=f'sponsored-campaign-{index}',
                amount=package.price,
                currency=package.currency,
                status='success',
                paid_at=now,
            )
            campaigns.append(campaign)

        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {campaign.pk for campaign in response.context['featured_product_campaigns']},
            {campaign.pk for campaign in campaigns},
        )
        for index in range(4):
            self.assertContains(response, f'Sponsored product {index}')

    def test_subscription_plans_page_lists_configured_plans_and_current_free_selection(self):
        response = self.client.get(reverse('subscription_plans'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Free')
        self.assertContains(response, 'Pro')
        self.assertContains(response, 'Business')
        self.assertContains(response, 'Current plan')

    def test_plan_cards_calculate_annual_total_and_discount_from_configured_prices(self):
        SubscriptionPlan.objects.filter(slug='pro').update(monthly_price=Decimal('4000.00'), annual_price=Decimal('35000.00'))
        response = self.client.get(reverse('subscription_plans'))
        self.assertEqual(response.status_code, 200)
        pro = next(item for item in response.context['plans'] if item['plan'].slug == 'pro')
        self.assertEqual(pro['annual_full_price'], 'NGN 48,000.00')
        self.assertEqual(pro['annual_savings'], 'NGN 13,000.00')
        self.assertEqual(pro['annual_discount_percent'], 27)
        self.assertEqual(pro['annual_monthly_equivalent'], 'NGN 2,916.67')
        self.assertContains(response, 'Save 27%')

    def test_subscription_checkout_uses_database_price_without_a_paystack_plan(self):
        SubscriptionPlan.objects.filter(slug='pro').update(monthly_price=Decimal('4000.00'), monthly_paystack_plan_code='PLN_wrong')
        with override_settings(PAYSTACK_SECRET_KEY='sk_test', PAYSTACK_SUBSCRIPTION_CURRENCY='NGN'):
            with patch('payments.views._paystack_request', return_value={'authorization_url': 'https://paystack.test/auth'}) as paystack_request:
                response = self.client.post(reverse('start_subscription'), {'billing_period': 'monthly'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(paystack_request.call_args.args[0], '/transaction/initialize')
        payload = paystack_request.call_args.kwargs['payload']
        self.assertEqual(payload['amount'], 400000)
        self.assertNotIn('plan', payload)

    def test_subscription_checkout_initializes_selected_period_as_one_time_payment(self):
        SubscriptionPlan.objects.filter(slug='pro').update(
            monthly_price=Decimal('4000.00'),
            annual_price=Decimal('35000.00'),
            monthly_paystack_plan_code='PLN_month',
            annual_paystack_plan_code='PLN_year',
        )
        with override_settings(
            PAYSTACK_SECRET_KEY='sk_test',
            PAYSTACK_SUBSCRIPTION_CURRENCY='NGN',
        ):
            for period, amount in [('monthly', 400000), ('yearly', 3500000)]:
                with patch('payments.views._paystack_request', return_value={
                    'authorization_url': 'https://paystack.test/auth',
                }) as paystack_request:
                    response = self.client.post(reverse('start_subscription'), {'billing_period': period})
                self.assertEqual(response.status_code, 303)
                payload = paystack_request.call_args.kwargs['payload']
                self.assertEqual(payload['amount'], amount)
                self.assertEqual(payload['currency'], 'NGN')
                self.assertNotIn('plan', payload)
                self.profile.refresh_from_db()
                self.assertEqual(self.profile.paystack_billing_period, period)
                self.assertEqual(self.profile.paystack_expected_amount, amount)

    def test_paystack_checkout_only_requires_provider_credentials(self):
        with override_settings(PAYSTACK_SECRET_KEY='', PAYSTACK_MONTHLY_PLAN_CODE='', PAYSTACK_MONTHLY_AMOUNT=0):
            response = self.client.post(reverse('start_subscription'), {'billing_period': 'monthly'})
        self.assertRedirects(response, reverse('subscription_plans'))
        self.assertFalse(self.profile.has_paid_plan())

    @patch('payments.views._paystack_request')
    @override_settings(PAYSTACK_SECRET_KEY='sk_test', PAYSTACK_SUBSCRIPTION_CURRENCY='NGN')
    def test_paystack_checkout_initializes_one_time_payment_without_plan_code(self, paystack_request):
        paystack_request.return_value = {'authorization_url': 'https://checkout.paystack.test/auth'}
        response = self.client.post(reverse('start_subscription'), {'billing_period': 'monthly'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response['Location'], 'https://checkout.paystack.test/auth')
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.subscription_status, 'pending')
        self.assertEqual(paystack_request.call_args.args[0], '/transaction/initialize')
        payload = paystack_request.call_args.kwargs['payload']
        self.assertEqual(payload['amount'], 500000)
        self.assertEqual(payload['currency'], 'NGN')
        self.assertNotIn('plan', payload)

    @patch('payments.views._paystack_request')
    @override_settings(PAYSTACK_SECRET_KEY='sk_test', PAYSTACK_SUBSCRIPTION_CURRENCY='NGN')
    def test_new_checkout_disables_legacy_recurring_renewal(self, paystack_request):
        from datetime import timedelta
        from django.utils import timezone
        from payments.models import Subscription

        subscription = Subscription.objects.create(
            seller=self.profile,
            plan=SubscriptionPlan.objects.get(slug='pro'),
            billing_interval='monthly',
            status='active',
            price=Decimal('5000.00'),
            currency='NGN',
            commission_percent=Decimal('2.00'),
            current_period_start=timezone.now(),
            current_period_end=timezone.now() + timedelta(days=30),
            automatic_renewal=True,
            provider_subscription_reference='SUB_legacy',
        )
        self.profile.paystack_email_token = 'legacy-email-token'
        self.profile.save(update_fields=['paystack_email_token'])
        paystack_request.side_effect = [
            {},
            {'authorization_url': 'https://checkout.paystack.test/auth'},
        ]

        response = self.client.post(reverse('start_subscription'), {'billing_period': 'monthly'})

        self.assertEqual(response.status_code, 303)
        self.assertEqual(paystack_request.call_args_list[0].args[0], '/subscription/disable')
        self.assertEqual(paystack_request.call_args_list[1].args[0], '/transaction/initialize')
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, 'cancel_at_period_end')
        self.assertFalse(subscription.automatic_renewal)

    @patch('payments.views._paystack_request')
    @override_settings(
        PAYSTACK_SECRET_KEY='sk_test',
        PAYSTACK_SUBSCRIPTION_AMOUNT=500000,
        PAYSTACK_SUBSCRIPTION_CURRENCY='NGN',
        PAYSTACK_MONTHLY_PLAN_CODE='PLN_monthly',
    )
    def test_paystack_callback_verifies_payment_before_activating(self, paystack_request):
        self.profile.paystack_reference = 'ref_valid'
        self.profile.paystack_expected_amount = 500000
        self.profile.paystack_plan_code = 'PLN_monthly'
        self.profile.paystack_billing_period = 'monthly'
        self.profile.save(update_fields=['paystack_reference', 'paystack_expected_amount', 'paystack_plan_code', 'paystack_billing_period'])
        paystack_request.return_value = {
            'status': 'success', 'reference': 'ref_valid', 'amount': 500000, 'currency': 'NGN',
            'customer': {'customer_code': 'CUS_x'},
            'subscription': {'subscription_code': 'SUB_x', 'email_token': 'TOKEN_x', 'plan': {'plan_code': 'PLN_monthly'}},
        }
        response = self.client.get(reverse('paystack_subscription_callback'), {'reference': 'ref_valid'})
        self.assertRedirects(response, reverse('subscription_dashboard'))
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.has_paid_plan())
        self.assertEqual(self.profile.paystack_subscription_code, 'SUB_x')
        self.assertEqual(self.profile.paystack_email_token, 'TOKEN_x')

    @override_settings(
        PAYSTACK_SECRET_KEY='sk_secret',
        PAYSTACK_WEBHOOK_SECRET='sk_secret',
        PAYSTACK_SUBSCRIPTION_CURRENCY='NGN',
        PAYSTACK_MONTHLY_PLAN_CODE='PLN_monthly',
    )
    @patch('payments.views._paystack_request')
    def test_paystack_webhook_signature_activates_subscription(self, paystack_request):
        self.profile.paystack_reference = 'ref_hook'
        self.profile.paystack_expected_amount = 500000
        self.profile.paystack_plan_code = 'PLN_monthly'
        self.profile.paystack_billing_period = 'monthly'
        self.profile.save(update_fields=['paystack_reference', 'paystack_expected_amount', 'paystack_billing_period', 'paystack_plan_code'])
        body = json.dumps({'event': 'charge.success', 'data': {
            'reference': 'ref_hook', 'amount': 500000, 'currency': 'NGN',
            'customer': {'email': self.user.email, 'customer_code': 'CUS_hook'},
            'subscription': {'subscription_code': 'SUB_hook'},
        }}).encode()
        signature = hmac.new(b'sk_secret', body, hashlib.sha512).hexdigest()
        paystack_request.return_value = {
            'status': 'success', 'reference': 'ref_hook', 'amount': 500000, 'currency': 'NGN',
            'customer': {'email': self.user.email, 'customer_code': 'CUS_hook'},
            'subscription': {'subscription_code': 'SUB_hook'},
        }
        response = self.client.post(reverse('paystack_subscription_webhook'), data=body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature)
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.has_paid_plan())

    @override_settings(
        PAYSTACK_SECRET_KEY='sk_test',
        PAYSTACK_SUBSCRIPTION_CURRENCY='NGN',
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    @patch('payments.views._paystack_request')
    def test_subscription_callback_activates_and_records_new_plan_payment(self, paystack_request):
        paystack_request.return_value = {
            'authorization_url': 'https://checkout.paystack.test/auth',
        }
        checkout = self.client.post(reverse('start_subscription'), {'billing_period': 'monthly'})
        self.assertEqual(checkout.status_code, 303)
        initialize_call = paystack_request.call_args
        self.assertEqual(initialize_call.args[0], '/transaction/initialize')
        self.assertEqual(initialize_call.kwargs['payload']['amount'], 500000)
        self.assertEqual(initialize_call.kwargs['payload']['currency'], 'NGN')
        self.assertNotIn('plan', initialize_call.kwargs['payload'])

        from payments.models import Subscription, SubscriptionEvent, SubscriptionInvoice, SubscriptionPayment
        subscription = Subscription.objects.get(seller=self.profile)
        payment = SubscriptionPayment.objects.get(subscription=subscription)
        paystack_request.return_value = {
            'status': 'success',
            'reference': payment.reference,
            'amount': 500000,
            'currency': 'NGN',
        }
        response = self.client.get(
            reverse('paystack_subscription_callback'),
            {'reference': payment.reference},
        )
        self.assertRedirects(response, reverse('subscription_dashboard'))
        self.profile.refresh_from_db()
        subscription.refresh_from_db()
        payment.refresh_from_db()
        invoice = SubscriptionInvoice.objects.get(payment=payment)
        self.assertEqual(subscription.status, 'active')
        self.assertFalse(subscription.automatic_renewal)
        self.assertEqual(payment.status, 'success')
        self.assertEqual(invoice.status, 'paid')
        self.assertTrue(self.profile.has_paid_plan())
        self.assertContains(
            self.client.get(reverse('subscription_dashboard')),
            reverse('subscription_invoice', args=[invoice.pk]),
        )
        self.assertContains(
            self.client.get(reverse('subscription_dashboard')),
            reverse('subscription_receipt', args=[invoice.pk]),
        )
        self.assertIn(reverse('subscription_invoice', args=[invoice.pk]), mail.outbox[-1].body)
        self.assertIn(reverse('subscription_receipt', args=[invoice.pk]), mail.outbox[-1].body)

        self.client.get(reverse('paystack_subscription_callback'), {'reference': payment.reference})
        self.assertEqual(
            SubscriptionEvent.objects.filter(subscription=subscription, event_type='payment_succeeded').count(),
            1,
        )

    def test_pending_subscription_checkout_preserves_legacy_paid_plan_entitlements(self):
        self.profile.subscription_status = 'active'
        self.profile.is_premium = True
        self.profile.save(update_fields=['subscription_status', 'is_premium'])
        from payments.models import Subscription
        from accounts.entitlements import plan_for_profile
        Subscription.objects.create(
            seller=self.profile,
            plan=SubscriptionPlan.objects.get(slug='business'),
            billing_interval='monthly',
            status='pending',
            price=Decimal('15000.00'),
            currency='NGN',
            commission_percent=Decimal('5.00'),
        )

        self.assertEqual(plan_for_profile(self.profile).slug, 'pro')
        self.assertTrue(self.profile.has_paid_plan())

    def test_subscription_cancellation_keeps_entitlement_until_period_end(self):
        from datetime import timedelta
        from django.utils import timezone
        from payments.models import Subscription, SubscriptionEvent

        subscription = Subscription.objects.create(
            seller=self.profile,
            plan=SubscriptionPlan.objects.get(slug='pro'),
            billing_interval='monthly',
            status='active',
            price=Decimal('5000.00'),
            currency='NGN',
            commission_percent=Decimal('2.00'),
            current_period_start=timezone.now(),
            current_period_end=timezone.now() + timedelta(days=30),
        )
        self.profile.subscription_status = 'active'
        self.profile.is_premium = True
        self.profile.save(update_fields=['subscription_status', 'is_premium'])

        response = self.client.post(reverse('subscription_portal'))

        self.assertRedirects(response, reverse('subscription_dashboard'))
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, 'cancel_at_period_end')
        self.assertTrue(subscription.cancel_at_period_end)
        self.assertTrue(self.profile.has_paid_plan())
        self.assertTrue(SubscriptionEvent.objects.filter(
            subscription=subscription,
            event_type='cancellation_scheduled',
        ).exists())

    @override_settings(
        PAYSTACK_SECRET_KEY='sk_test',
        PAYSTACK_SUBSCRIPTION_CURRENCY='NGN',
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    @patch('payments.views._paystack_request')
    def test_manual_renewal_payment_is_verified_and_marks_invoice_paid(self, paystack_request):
        from datetime import timedelta
        from django.utils import timezone
        from payments.models import Subscription, SubscriptionInvoice, SubscriptionPayment

        subscription = Subscription.objects.create(
            seller=self.profile,
            plan=SubscriptionPlan.objects.get(slug='pro'),
            billing_interval='monthly',
            status='active',
            price=Decimal('5000.00'),
            currency='NGN',
            commission_percent=Decimal('2.00'),
            current_period_start=timezone.now(),
            current_period_end=timezone.now() + timedelta(days=10),
        )
        invoice = SubscriptionInvoice.objects.create(
            invoice_number='LH-SUB-TEST-MANUAL',
            seller=self.profile,
            subscription=subscription,
            amount=Decimal('5000.00'),
            currency='NGN',
            status='open',
            billing_period_start=subscription.current_period_end,
            billing_period_end=subscription.current_period_end + timedelta(days=30),
            line_items=[{'description': 'Pro renewal', 'amount': '5000.00', 'currency': 'NGN'}],
        )
        paystack_request.return_value = {'authorization_url': 'https://checkout.paystack.test/renew'}

        response = self.client.post(reverse('subscription_renew', args=[invoice.pk]))
        self.assertEqual(response.status_code, 303)
        payment = SubscriptionPayment.objects.get(subscription=subscription)
        paystack_request.return_value = {
            'status': 'success',
            'reference': payment.reference,
            'amount': 500000,
            'currency': 'NGN',
            'authorization': {'reusable': False},
        }
        response = self.client.get(
            reverse('paystack_subscription_callback'),
            {'reference': payment.reference},
        )

        self.assertRedirects(response, reverse('subscription_dashboard'))
        invoice.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'success')
        self.assertEqual(invoice.status, 'paid')

    def test_ai_monthly_request_limit_is_enforced_and_usage_is_recorded(self):
        from accounts.entitlements import add_ai_token_usage, mark_ai_request_failed, reserve_ai_request
        from payments.models import AIUsage

        SubscriptionPlan.objects.filter(slug='free').update(ai_requests_per_month=1)

        usage_id = reserve_ai_request(self.profile)
        self.assertIsNotNone(usage_id)
        self.assertIsNone(reserve_ai_request(self.profile))
        mark_ai_request_failed(usage_id)
        add_ai_token_usage(usage_id, input_tokens=12, output_tokens=8)

        usage = AIUsage.objects.get(pk=usage_id)
        self.assertEqual(usage.request_count, 1)
        self.assertEqual(usage.failed_request_count, 1)
        self.assertEqual(usage.input_tokens, 12)
        self.assertEqual(usage.output_tokens, 8)

    def test_legacy_subscription_payment_rejects_unconfigured_plan_code(self):
        self.profile.paystack_reference = 'ref_unknown_plan'
        self.profile.paystack_expected_amount = 500000
        self.profile.paystack_plan_code = 'PLN_not_configured'
        self.profile.save(update_fields=['paystack_reference', 'paystack_expected_amount', 'paystack_plan_code'])

        from payments.views import _record_subscription_payment
        result = _record_subscription_payment(self.profile, 'ref_unknown_plan', {
            'status': 'success',
            'reference': 'ref_unknown_plan',
            'amount': 500000,
            'currency': 'NGN',
        })

        self.assertFalse(result)
        self.assertFalse(self.profile.subscriptions.exists())

    def test_dashboard_settings_and_payout_routes_are_seller_scoped(self):
        from payments.models import SellerPayoutAccount
        settings_response = self.client.get(reverse('account_settings'))
        self.assertEqual(settings_response.status_code, 200)
        self.assertContains(settings_response, 'Store policies')
        self.assertContains(settings_response, 'store_currency')
        payout_response = self.client.get(reverse('payout_settings'))
        self.assertEqual(payout_response.status_code, 200)
        self.assertContains(payout_response, 'Payments &amp; Payouts')
        stranger = User.objects.create_user(username='payout-stranger', password='test-password')
        SellerPayoutAccount.objects.create(seller=stranger.profile, bank_code='044', account_number_last4='0001', account_name='Other', status='verified')
        self.assertNotContains(payout_response, 'Other')

    def test_account_settings_preloads_saved_store_values_and_logo_preview(self):
        self.profile.store_name = 'Honey Goods'
        self.profile.store_description = 'Small-batch honey and candles'
        self.profile.store_policies = 'Returns accepted within 14 days'
        self.profile.store_contact_email = 'store@example.com'
        self.profile.store_phone = '+1 555 0100'
        self.profile.store_location = 'Austin, TX'
        self.profile.store_currency = 'GHS'
        self.profile.store_hours = 'Monday – Friday, 9:00 AM – 5:00 PM'
        self.profile.store_open_day = 'monday'
        self.profile.store_close_day = 'friday'
        self.profile.store_announcement = 'Spring collection is live'
        self.profile.store_logo = 'store_logos/honey-goods.png'
        self.profile.save()

        response = self.client.get(reverse('account_settings'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Honey Goods"')
        self.assertContains(response, 'Small-batch honey and candles')
        self.assertContains(response, 'Returns accepted within 14 days')
        self.assertContains(response, 'value="store@example.com"')
        self.assertContains(response, 'value="+1 555 0100"')
        self.assertContains(response, 'value="Austin, TX"')
        self.assertContains(response, 'value="GHS" selected')
        self.assertContains(response, 'Monday – Friday, 9:00 AM – 5:00 PM')
        self.assertContains(response, 'value="monday" selected')
        self.assertContains(response, 'value="friday" selected')
        self.assertContains(response, 'Spring collection is live')
        self.assertContains(response, 'store_logos/honey-goods.png')

    @override_settings(PAYSTACK_SECRET_KEY='sk_secret', PAYSTACK_WEBHOOK_SECRET='whsec')
    @patch('payments.views._paystack_request')
    def test_signed_webhook_verifies_order_and_is_idempotent(self, paystack_request):
        import hashlib, hmac, json
        from payments.models import PaystackPayment, FinancialLedgerEntry
        self.profile.store_currency = 'NGN'
        self.profile.save(update_fields=['store_currency'])
        from products.models import Product
        product = Product.objects.create(profile=self.profile, title='Webhook item', description='Test product', price=Decimal('50.00'))
        order = Order.objects.create(product=product, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=Decimal('50.00'))
        payment = PaystackPayment.objects.create(order=order, reference='wh-reference', currency='NGN', gross_amount=50, platform_commission=2.5, seller_amount=47.5)
        payload = {'event': 'charge.success', 'data': {'reference': payment.reference, 'id': 123}}
        body = json.dumps(payload).encode()
        signature = hmac.new(b'whsec', body, hashlib.sha512).hexdigest()
        paystack_request.return_value = {'status': 'success', 'reference': payment.reference, 'amount': 5000, 'currency': 'NGN', 'id': 123}
        webhook = reverse('paystack_product_webhook')
        response = self.client.post(webhook, data=body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature)
        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertTrue(order.is_paid)
        self.assertEqual(FinancialLedgerEntry.objects.filter(payment=payment).count(), 3)
        response = self.client.post(webhook, data=body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FinancialLedgerEntry.objects.filter(payment=payment).count(), 3)

    def test_settings_page_shows_paystack_billing_and_themes(self):
        response = self.client.get(reverse('account_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Paystack')
        self.assertContains(response, 'Store logo')
        self.assertContains(response, 'store-logo-preview')
        self.assertContains(response, 'Honey')
        self.assertContains(response, 'Midnight')

    def test_settings_page_shows_subscription_invoice_history_and_password_toggles(self):
        plan = SubscriptionPlan.objects.create(name='Settings history plan', slug='settings-history-plan')
        subscription = Subscription.objects.create(
            seller=self.profile,
            plan=plan,
            price=Decimal('5000.00'),
            currency='NGN',
            commission_percent=Decimal('5.00'),
        )
        invoice = SubscriptionInvoice.objects.create(
            invoice_number='LH-SETTINGS-001',
            seller=self.profile,
            subscription=subscription,
            amount=Decimal('5000.00'),
            currency='NGN',
        )

        response = self.client.get(reverse('account_settings'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Subscription invoices')
        self.assertContains(response, 'LH-SETTINGS-001')
        self.assertContains(response, reverse('subscription_invoice', args=[invoice.pk]))
        self.assertContains(response, 'lh-form input[type=password]')
        self.assertContains(response, 'Show password')


class PlatformAdminTests(TestCase):
    def test_platform_admin_requires_superuser(self):
        user = User.objects.create_user(username='creator', password='test-password')
        self.client.force_login(user)
        response = self.client.get(reverse('platform_admin'))
        self.assertEqual(response.status_code, 302)

    def test_superuser_can_view_analytics_and_update_platform_controls(self):
        admin = User.objects.create_superuser(username='root', email='root@example.com', password='test-password')
        self.client.force_login(admin)
        response = self.client.get(reverse('platform_admin'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Gross order revenue')
        response = self.client.post(reverse('platform_admin'), {
            'action': 'platform_settings',
            'registrations_enabled': '', 'maintenance_mode': 'on', 'announcement': 'Scheduled maintenance',
            'commission_percent': '5.00', 'supported_currencies': 'NGN,GHS,KES,ZAR',
            'supported_countries': 'NG,GH,KE,ZA',
            'payment_fee_allocation': 'platform', 'payouts_suspended': 'on',
        })
        self.assertRedirects(response, reverse('custom_platform_admin'))
        platform_settings = PlatformSettings.objects.get(pk=1)
        self.assertTrue(platform_settings.maintenance_mode)
        self.assertFalse(platform_settings.registrations_enabled)
        self.assertEqual(platform_settings.announcement, 'Scheduled maintenance')

    def test_platform_maintenance_mode_hides_public_home_from_non_superusers(self):
        PlatformSettings.objects.create(pk=1, maintenance_mode=True)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 503)

    def test_reports_page_shows_store_logos_and_spark_charts(self):
        admin = User.objects.create_superuser(username='rep-root', email='rep-root@example.com', password='test-password')
        self.client.force_login(admin)
        seller = User.objects.create_user(username='rep-seller', password='test-password')
        seller.profile.store_logo = 'store_logos/rep-seller.png'
        seller.profile.store_name = 'Rep Store'
        seller.profile.save()
        from products.models import Product
        product = Product.objects.create(profile=seller.profile, title='Rep item', description='x', price=Decimal('10.00'))
        Order.objects.create(product=product, buyer_email='b@example.com', buyer_name='Buyer', amount_paid=Decimal('10.00'), is_paid=True)
        response = self.client.get(reverse('custom_platform_reports'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '/media/store_logos/rep-seller.png')
        self.assertContains(response, 'spark-new-accounts')
        self.assertContains(response, 'spark-new-stores')
        self.assertContains(response, 'spark-ai-requests')
        self.assertContains(response, 'spark-ai-failures')
        self.assertContains(response, 'cdn.jsdelivr.net/npm/chart.js')

    def test_marketplace_page_loads_store_logos(self):
        admin = User.objects.create_superuser(username='mk-root', email='mk-root@example.com', password='test-password')
        self.client.force_login(admin)
        seller = User.objects.create_user(username='mk-seller', password='test-password')
        seller.profile.store_logo = 'store_logos/mk-seller.png'
        seller.profile.save()
        from products.models import Product
        Product.objects.create(profile=seller.profile, title='Mk item', description='x', price=Decimal('10.00'))
        response = self.client.get(reverse('custom_platform_marketplace'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '/media/store_logos/mk-seller.png')

    def test_accounts_page_loads_store_logos(self):
        admin = User.objects.create_superuser(username='ac-root', email='ac-root@example.com', password='test-password')
        self.client.force_login(admin)
        seller = User.objects.create_user(username='ac-seller', password='test-password')
        seller.profile.store_logo = 'store_logos/ac-seller.png'
        seller.profile.save()
        response = self.client.get(reverse('custom_platform_accounts'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '/media/store_logos/ac-seller.png')


class AnnouncementDurationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='ann-owner', email='ann-owner@example.com', password='test-password')
        self.profile = self.owner.profile

    def test_platform_announcement_duration_sets_expiry_and_hides_when_expired(self):
        from django.core.cache import cache
        admin = User.objects.create_superuser(username='ann-root', email='ann-root@example.com', password='test-password')
        self.client.force_login(admin)
        cache.clear()
        before = timezone.now()
        response = self.client.post(reverse('platform_admin'), {
            'action': 'platform_settings', 'registrations_enabled': 'on',
            'announcement': 'Weekend sale is live', 'announcement_duration': '1d',
            'commission_percent': '5.00', 'supported_currencies': 'NGN,GHS,KES,ZAR',
            'supported_countries': 'NG,GH,KE,ZA', 'payment_fee_allocation': 'platform',
        })
        self.assertRedirects(response, reverse('custom_platform_admin'))
        platform_settings = PlatformSettings.current()
        self.assertEqual(platform_settings.announcement, 'Weekend sale is live')
        self.assertIsNotNone(platform_settings.announcement_expires_at)
        self.assertTrue(before + timedelta(hours=23) < platform_settings.announcement_expires_at < timezone.now() + timedelta(hours=25))
        cache.clear()
        self.assertContains(self.client.get(reverse('home')), 'Weekend sale is live')
        platform_settings.announcement_expires_at = timezone.now() - timedelta(minutes=1)
        platform_settings.save(update_fields=['announcement_expires_at'])
        cache.clear()
        self.assertNotContains(self.client.get(reverse('home')), 'Weekend sale is live')

    def test_seller_announcement_duration_sets_expiry(self):
        from accounts.forms import AccountSettingsForm
        form = AccountSettingsForm({
            'email': self.owner.email, 'theme': 'honey',
            'store_announcement': 'New arrivals this week', 'announcement_duration': '7d',
        }, user=self.owner)
        self.assertTrue(form.is_valid(), form.errors)
        before = timezone.now()
        form.save()
        self.profile.refresh_from_db()
        self.assertIsNotNone(self.profile.store_announcement_expires_at)
        self.assertTrue(before + timedelta(days=6, hours=23) < self.profile.store_announcement_expires_at < timezone.now() + timedelta(days=7, hours=1))
        self.assertTrue(self.profile.store_announcement_active)

    def test_expired_store_announcement_hidden_from_public_store(self):
        self.profile.store_announcement = 'Expired promo XYZ'
        self.profile.store_announcement_expires_at = timezone.now() - timedelta(hours=1)
        self.profile.save()
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertNotContains(response, 'Expired promo XYZ')
        self.profile.store_announcement_expires_at = timezone.now() + timedelta(days=2)
        self.profile.save(update_fields=['store_announcement_expires_at'])
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertContains(response, 'Expired promo XYZ')

    def test_clearing_seller_announcement_clears_expiry(self):
        from accounts.forms import AccountSettingsForm
        self.profile.store_announcement = 'Temporary'
        self.profile.store_announcement_expires_at = timezone.now() + timedelta(days=1)
        self.profile.save()
        form = AccountSettingsForm({
            'email': self.owner.email, 'theme': 'honey',
            'store_announcement': '', 'announcement_duration': 'keep',
        }, user=self.owner)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.store_announcement, '')
        self.assertIsNone(self.profile.store_announcement_expires_at)


class AnnouncementStyleTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='style-owner', email='style-owner@example.com', password='test-password')
        self.profile = self.owner.profile

    def test_default_announcement_styles_when_none_set(self):
        ps = PlatformSettings.current()
        self.assertEqual(ps.announcement_bg_color, '#0f172a')
        self.assertEqual(ps.announcement_text_color, '#ffffff')
        self.assertEqual(self.profile.store_announcement_bg_color, '#fefce8')
        self.assertEqual(self.profile.store_announcement_text_color, '#854d0e')

    def test_platform_announcement_styles_are_persisted_and_rendered(self):
        from django.core.cache import cache
        admin = User.objects.create_superuser(username='style-root', email='style-root@example.com', password='test-password')
        self.client.force_login(admin)
        cache.clear()
        self.client.post(reverse('platform_admin'), {
            'action': 'platform_settings', 'registrations_enabled': 'on',
            'announcement': 'Styled platform banner', 'announcement_duration': '7d',
            'announcement_bg_color': '#ff0000', 'announcement_text_color': '#00ff00',
            'announcement_border_color': '#0000ff', 'announcement_height': '70px',
            'announcement_image': 'https://example.com/banner.png',
            'commission_percent': '5.00', 'supported_currencies': 'NGN,GHS,KES,ZAR',
            'supported_countries': 'NG,GH,KE,ZA', 'payment_fee_allocation': 'platform',
        })
        ps = PlatformSettings.current()
        self.assertEqual(ps.announcement_bg_color, '#ff0000')
        self.assertEqual(ps.announcement_text_color, '#00ff00')
        self.assertEqual(ps.announcement_border_color, '#0000ff')
        self.assertEqual(ps.announcement_height, '70px')
        self.assertEqual(ps.announcement_image, 'https://example.com/banner.png')
        cache.clear()
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'Styled platform banner')
        self.assertContains(response, 'background: #ff0000')
        self.assertContains(response, 'color: #00ff00')
        self.assertContains(response, 'border: 1px solid #0000ff')
        self.assertContains(response, 'height: 70px')
        self.assertContains(response, 'https://example.com/banner.png')

    def test_store_announcement_styles_are_persisted_via_form(self):
        from accounts.forms import AccountSettingsForm
        form = AccountSettingsForm({
            'email': self.owner.email, 'username_slug': self.profile.username_slug, 'theme': 'honey',
            'store_announcement': 'Styled store banner', 'announcement_duration': '30d',
            'announcement_bg_color': '#111111', 'announcement_text_color': '#eeeeee',
            'announcement_border_color': '#333333', 'announcement_height': '90px',
            'announcement_image': 'https://example.com/store-banner.jpg',
        }, user=self.owner)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.store_announcement_bg_color, '#111111')
        self.assertEqual(self.profile.store_announcement_text_color, '#eeeeee')
        self.assertEqual(self.profile.store_announcement_border_color, '#333333')
        self.assertEqual(self.profile.store_announcement_height, '90px')
        self.assertEqual(self.profile.store_announcement_image, 'https://example.com/store-banner.jpg')

    def test_store_announcement_styles_render_on_public_profile(self):
        self.profile.store_announcement = 'Styled store banner'
        self.profile.store_announcement_bg_color = '#111111'
        self.profile.store_announcement_text_color = '#eeeeee'
        self.profile.store_announcement_border_color = '#333333'
        self.profile.store_announcement_height = '90px'
        self.profile.store_announcement_image = 'https://example.com/store-banner.jpg'
        self.profile.save()
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertEqual(response.status_code, 200, response.content.decode()[:200])
        self.assertContains(response, 'Styled store banner')
        self.assertContains(response, 'background: #111111')
        self.assertContains(response, 'color: #eeeeee')
        self.assertContains(response, 'border: 1px solid #333333')
        self.assertContains(response, 'height: 90px')
        self.assertContains(response, 'https://example.com/store-banner.jpg')


class AccountTypeAndPortalRoutingTests(TestCase):
    def test_register_as_buyer_creates_buyer_profile_and_login_routes_to_buyer_portal(self):
        response = self.client.post(reverse('register'), {
            'username': 'buyer123',
            'email': 'buyer123@example.com',
            'password1': 'strongpassword123',
            'password2': 'strongpassword123',
            'account_type': 'buyer',
        })
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('login'))
        user = User.objects.get(username='buyer123')
        self.assertEqual(user.profile.account_type, 'buyer')
        # Activate and log in
        user.is_active = True
        user.save()
        login_resp = self.client.post(reverse('login'), {
            'username': 'buyer123',
            'password': 'strongpassword123',
        })
        self.assertRedirects(login_resp, reverse('buyer_dashboard'))

    def test_register_as_seller_creates_seller_profile_and_login_routes_to_seller_portal(self):
        response = self.client.post(reverse('register'), {
            'username': 'seller123',
            'email': 'seller123@example.com',
            'password1': 'strongpassword123',
            'password2': 'strongpassword123',
            'account_type': 'seller',
        })
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('login'))
        user = User.objects.get(username='seller123')
        self.assertEqual(user.profile.account_type, 'seller')
        # Activate and log in
        user.is_active = True
        user.save()
        login_resp = self.client.post(reverse('login'), {
            'username': 'seller123',
            'password': 'strongpassword123',
        })
        self.assertRedirects(login_resp, reverse('dashboard'))

    def test_professional_registration_creates_portfolio_account_and_dashboard(self):
        response = self.client.post(reverse('register'), {
            'username': 'designer123',
            'email': 'designer@example.com',
            'password1': 'strongpassword123',
            'password2': 'strongpassword123',
            'account_type': 'professional',
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='designer123')
        self.assertEqual(user.profile.account_type, 'professional')
        self.assertEqual(user.profile.profile_type, 'portfolio')

        user.is_active = True
        user.save()
        self.client.force_login(user)
        dashboard = self.client.get(reverse('dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertTemplateUsed(dashboard, 'professional/dashboard.html')
        self.assertEqual(self.client.get(reverse('manage_links')).status_code, 200)
        self.assertEqual(self.client.get(reverse('manage_products')).status_code, 403)
        self.assertEqual(self.client.get(reverse('chart_data')).status_code, 403)
        settings_response = self.client.get(reverse('account_settings'))
        self.assertNotContains(settings_response, 'Subscription &amp; Billing')

    def test_professional_public_page_shows_career_projects_skills_and_contact(self):
        user = User.objects.create_user(username='portfolio_user', email='portfolio@example.com', password='password123')
        profile = user.profile
        profile.account_type = 'professional'
        profile.profile_type = 'portfolio'
        profile.display_name = 'Portfolio User'
        profile.bio = 'Product designer and researcher.'
        profile.skills = 'Research, Product design\nPrototyping'
        profile.experience = 'Senior designer, Example Co.\nProduct designer, Studio Two'
        profile.portfolio_projects = 'Mobile banking redesign | https://example.com/project | Improved the onboarding flow.'
        profile.is_hiring = True
        profile.save()

        response = self.client.get(reverse('public_profile', kwargs={'username_slug': profile.username_slug}))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'professional/portfolio_website.html')
        self.assertContains(response, 'Featured Projects')
        self.assertContains(response, 'Mobile banking redesign')
        self.assertContains(response, 'Prototyping')
        self.assertContains(response, 'Senior designer, Example Co.')
        self.assertContains(response, 'Product designer, Studio Two')
        self.assertContains(response, 'mailto:portfolio@example.com')
        self.assertContains(response, 'Open to opportunities')

    def test_portfolio_theme_defaults_to_default(self):
        user = User.objects.create_user(username='theme_user', email='theme@example.com', password='password123')
        self.assertEqual(user.profile.portfolio_theme, 'default')

    def test_owner_can_select_dark_modern_portfolio_theme(self):
        user = User.objects.create_user(username='theme_owner', email='themeowner@example.com', password='password123')
        self.client.force_login(user)
        response = self.client.post(reverse('account_settings'), {
            'action': 'portfolio_theme',
            'portfolio_theme': 'dark_modern',
        })
        self.assertEqual(response.status_code, 302)
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.portfolio_theme, 'dark_modern')

    def test_dark_modern_theme_renders_on_public_portfolio(self):
        user = User.objects.create_user(username='theme_dark', email='themedark@example.com', password='password123')
        profile = user.profile
        profile.account_type = 'professional'
        profile.profile_type = 'portfolio'
        profile.display_name = 'Theme Dark User'
        profile.bio = 'A dark portfolio owner.'
        profile.skills = 'Design, Development'
        profile.experience = 'Senior designer, Example Co.'
        profile.portfolio_projects = 'Dark project | https://example.com/dark | A dark themed project.'
        profile.is_hiring = True
        profile.portfolio_theme = 'dark_modern'
        profile.save()

        response = self.client.get(reverse('public_profile', kwargs={'username_slug': profile.username_slug}))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portfolios/themes/dark_modern/home.html')
        self.assertContains(response, 'Theme Dark User')
        self.assertContains(response, 'A dark portfolio owner.')
        self.assertContains(response, 'Dark project')
        self.assertContains(response, 'Open to opportunities')

    def test_different_users_have_independent_portfolio_themes(self):
        user_a = User.objects.create_user(username='theme_a', email='a@example.com', password='password123')
        user_b = User.objects.create_user(username='theme_b', email='b@example.com', password='password123')

        user_a.profile.portfolio_theme = 'dark_modern'
        user_a.profile.save(update_fields=['portfolio_theme'])
        user_b.profile.portfolio_theme = 'default'
        user_b.profile.save(update_fields=['portfolio_theme'])

        user_a.profile.refresh_from_db()
        user_b.profile.refresh_from_db()
        self.assertEqual(user_a.profile.portfolio_theme, 'dark_modern')
        self.assertEqual(user_b.profile.portfolio_theme, 'default')

    def test_theme_selection_persists_after_login(self):
        user = User.objects.create_user(username='theme_persist', email='persist@example.com', password='password123')
        user.profile.portfolio_theme = 'dark_modern'
        user.profile.save(update_fields=['portfolio_theme'])

        self.client.force_login(user)
        response = self.client.get(reverse('account_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dark_modern')
        self.client.logout()

        # Theme should still be in database after logout
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.portfolio_theme, 'dark_modern')

    def test_invalid_portfolio_theme_is_rejected(self):
        user = User.objects.create_user(username='theme_invalid', email='invalid@example.com', password='password123')
        self.client.force_login(user)
        response = self.client.post(reverse('account_settings'), {
            'action': 'portfolio_theme',
            'portfolio_theme': 'invalid_theme',
        })
        self.assertEqual(response.status_code, 302)
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.portfolio_theme, 'default')


    def test_profile_form_saves_repeatable_portfolio_items_separately(self):
        user = User.objects.create_user(username='portfolio_editor', password='password123')
        profile = user.profile
        profile.account_type = 'professional'
        profile.profile_type = 'portfolio'
        profile.display_name = 'Portfolio Editor'
        profile.save()

        data = QueryDict('', mutable=True)
        data.update({
            'professional_items_submitted': '1',
            'display_name': profile.display_name,
            'username_slug': profile.username_slug,
            'profile_type': 'portfolio',
            'bio': 'A professional profile',
            'skills': '',
            'experience': '',
            'portfolio_projects': '',
        })
        data.setlist('skill_item', ['Research', 'Product design'])
        data.setlist('experience_item', ['Designer at Studio One', 'Lead at Studio Two'])
        data.setlist('project_title', ['Portfolio redesign'])
        data.setlist('project_url', ['https://example.com/portfolio'])
        data.setlist('project_description', ['Built a new case-study layout'])
        form = ProfileEditForm(data=data, instance=profile, user=user)

        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        profile.refresh_from_db()
        self.assertEqual(profile.skills, 'Research\nProduct design')
        self.assertEqual(profile.experience, 'Designer at Studio One\nLead at Studio Two')
        self.assertEqual(
            profile.portfolio_projects,
            'Portfolio redesign|https://example.com/portfolio|Built a new case-study layout',
        )
        self.client.force_login(user)
        edit_response = self.client.get(reverse('edit_profile'))
        self.assertEqual(edit_response.status_code, 200)
        self.assertContains(edit_response, 'value="Research"')
        self.assertContains(edit_response, 'Designer at Studio One')
        self.assertContains(edit_response, 'value="Portfolio redesign"')

    def test_home_view_for_unauthenticated_user_shows_landing_page(self):
        self.client.logout()
        seller = User.objects.create_user(username='public-landing-seller', password='password123')
        Product.objects.create(
            profile=seller.profile,
            title='Public landing product',
            description='A product for guests',
        )
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'home.html')
        self.assertNotContains(response, 'data-bookmark-toggle')

    def test_authenticated_home_page_shows_product_save_controls_and_bookmark_state(self):
        user = User.objects.create_user(username='landing-buyer', password='password123')
        product = Product.objects.create(
            profile=user.profile,
            title='Landing product',
            description='A product for signed-in visitors',
        )
        ProductBookmark.objects.create(user=user, product=product)
        self.client.force_login(user)

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-bookmark-toggle')
        self.assertContains(response, f'data-product-id="{product.pk}"')
        self.assertContains(response, 'aria-pressed="true"')
        self.assertIn(product.pk, response.context['bookmarked_product_ids'])

    def test_home_view_shows_dashboard_and_logout_to_authenticated_seller(self):
        user = User.objects.create_user(username='testseller', password='password123')
        user.profile.account_type = 'seller'
        user.profile.save()
        self.client.force_login(user)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('dashboard'))
        self.assertContains(response, 'Log out')
        navbar = response.content.split(b'<main', 1)[0]
        self.assertNotIn(reverse('login').encode(), navbar)
        self.assertNotIn(reverse('register').encode(), navbar)

    def test_home_view_shows_dashboard_and_logout_to_authenticated_buyer(self):
        user = User.objects.create_user(username='testbuyer', password='password123')
        user.profile.account_type = 'buyer'
        user.profile.save()
        self.client.force_login(user)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        navbar = response.content.split(b'<main', 1)[0]
        self.assertIn(reverse('buyer_dashboard').encode(), navbar)
        self.assertContains(response, 'Log out')
        self.assertNotIn(reverse('login').encode(), navbar)
        self.assertNotIn(reverse('register').encode(), navbar)

    def test_home_view_shows_dashboard_and_logout_to_authenticated_superuser(self):
        admin = User.objects.create_superuser(username='testadmin', email='adm@example.com', password='password123')
        self.client.force_login(admin)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('platform_admin'))
        self.assertContains(response, 'Log out')
        navbar = response.content.split(b'<main', 1)[0]
        self.assertNotIn(reverse('login').encode(), navbar)
        self.assertNotIn(reverse('register').encode(), navbar)

    def test_seller_dashboard_redirects_buyer_to_buyer_dashboard(self):
        user = User.objects.create_user(username='buyer_user', password='password123')
        user.profile.account_type = 'buyer'
        user.profile.save()
        self.client.force_login(user)
        response = self.client.get(reverse('dashboard'))
        self.assertRedirects(response, reverse('buyer_dashboard'))

    def test_explore_products_view_loads_successfully(self):
        response = self.client.get(reverse('explore_products'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'products/explore_products.html')

    def test_explore_stores_view_loads_successfully(self):
        response = self.client.get(reverse('explore_stores'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/explore_stores.html')

    def test_home_view_does_not_promote_unpaid_sponsored_flags(self):
        from products.models import Testimonial

        # Create seller profiles
        seller1 = User.objects.create_user(username='seller_one', email='s1@example.com', password='pass').profile
        seller1.display_name = 'Seller One'
        seller1.is_sponsored = True
        seller1.save()

        seller2 = User.objects.create_user(username='seller_two', email='s2@example.com', password='pass').profile
        seller2.display_name = 'Seller Two'
        seller2.is_sponsored = False
        seller2.save()

        p_regular = Product.objects.create(profile=seller2, title='Regular Book', is_active=True, is_sponsored=False)
        p_sponsored = Product.objects.create(profile=seller1, title='Sponsored Tool', is_active=True, is_sponsored=True)
        Testimonial.objects.create(
            profile=seller1,
            author_name='Public customer',
            quote='The store was easy to use.',
            is_public=True,
        )
        Testimonial.objects.create(
            profile=seller1,
            author_name='Private customer',
            quote='This feedback is private.',
            is_public=False,
        )

        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        featured_products = list(response.context['featured_products'])
        self.assertTrue(len(featured_products) >= 2)
        # Legacy seller-controlled flags do not create paid ad placements.
        self.assertIn(p_sponsored, featured_products)
        self.assertEqual(list(response.context['sponsored_campaigns']), [])

        featured_stores = list(response.context['featured_stores'])
        self.assertTrue(len(featured_stores) >= 2)
        self.assertIn(seller1, featured_stores)
        self.assertEqual(list(response.context['public_testimonials']), list(
            Testimonial.objects.filter(is_public=True, profile__store_visible=True, profile__user__is_active=True)
        ))
        self.assertContains(response, 'Your online hub in three steps')
        self.assertContains(response, 'Creator Monthly')
        self.assertContains(response, 'Frequently asked questions')
        self.assertContains(response, 'Meet creators building on Whosestore')
        self.assertContains(response, 'href="/#how-it-works"')
        self.assertContains(response, 'href="/#creator-spotlights"')
        self.assertContains(response, 'id="how-it-works"')
        self.assertContains(response, 'id="creator-spotlights"')
        self.assertContains(response, 'The store was easy to use.')
        self.assertNotContains(response, 'This feedback is private.')
        self.assertNotContains(response, '>Buyer Portal</span>')


class ProfessionalResumeImportTests(TestCase):
    SAMPLE_RESUME = '''Ada Lovelace
Product Designer
ada@example.com | https://adadesigns.com | https://twitter.com/ada_designs | https://instagram.com/ada.designs

PROFESSIONAL SUMMARY
Product designer with 6 years of experience crafting fintech onboarding flows.

SKILLS
Figma, User Research, Prototyping • Design Systems

WORK EXPERIENCE
Senior Product Designer, Acme Bank (2021-Present)
UX Designer, Bright Apps (2018-2021)

PROJECTS
Bank Onboarding Redesign | https://example.com/onboarding | Led end-to-end redesign.

EDUCATION
BSc, University of London
'''

    def setUp(self):
        self.user = User.objects.create_user(username='resume_pro', email='resume-pro@example.com', password='test-password')
        self.profile = self.user.profile
        self.profile.account_type = 'professional'
        self.profile.profile_type = 'portfolio'
        self.profile.display_name = 'Old Name'
        self.profile.bio = 'Old bio'
        self.profile.save()

    def _upload(self, name='resume.pdf', content=b'%PDF-1.4 fake', content_type='application/pdf'):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, content, content_type=content_type)

    def test_resume_generates_custom_instruction_suggestion(self):
        from accounts.resume_import import suggest_custom_instructions
        suggestion = suggest_custom_instructions(self.SAMPLE_RESUME)
        self.assertIn('uploaded resume as the source of truth', suggestion)
        self.assertIn('Product designer with 6 years of experience', suggestion)
        self.assertIn('Figma, User Research, Prototyping, Design Systems', suggestion)
        self.assertIn('Senior Product Designer, Acme Bank (2021-Present)', suggestion)
        self.assertIn('Bank Onboarding Redesign', suggestion)
        self.assertLessEqual(len(suggestion), 2000)

    def test_professional_ai_settings_displays_resume_suggestion_without_saving_it(self):
        from chat.models import ProfessionalAIConfig, ProfessionalResume
        self.client.force_login(self.user)
        config = ProfessionalAIConfig.objects.create(
            profile=self.profile,
            custom_instructions='Keep my current instructions.',
        )
        resume = ProfessionalResume.objects.create(
            profile=self.profile,
            file=self._upload(),
            extracted_text=self.SAMPLE_RESUME,
        )
        try:
            response = self.client.get(reverse('professional_ai_settings'))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'Suggested from your uploaded resume')
            self.assertContains(response, 'Retry suggestion')
            self.assertContains(response, 'Use suggestion')
            self.assertContains(response, 'Bank Onboarding Redesign')
            self.assertContains(response, 'Keep my current instructions.')
            self.assertContains(response, "field.value = JSON.parse(suggestionNode.textContent)")
            config.refresh_from_db()
            self.assertEqual(config.custom_instructions, 'Keep my current instructions.')
        finally:
            resume.file.delete(save=False)

    def test_professional_ai_settings_saves_custom_instruction_suggestion(self):
        from accounts.resume_import import suggest_custom_instructions
        from chat.models import ProfessionalAIConfig, ProfessionalResume
        self.client.force_login(self.user)
        config = ProfessionalAIConfig.objects.create(profile=self.profile)
        resume = ProfessionalResume.objects.create(
            profile=self.profile,
            file=self._upload(),
            extracted_text=self.SAMPLE_RESUME,
        )
        suggestion = suggest_custom_instructions(self.SAMPLE_RESUME)
        try:
            response = self.client.post(reverse('professional_ai_settings'), {
                'action': 'save_config',
                'assistant_name': 'Career Assistant',
                'welcome_message': 'Ask about my work.',
                'tone': 'professional',
                'custom_instructions': suggestion,
                'enabled': 'on',
                'human_handoff': 'on',
            })
            self.assertRedirects(response, reverse('professional_ai_settings'))
            config.refresh_from_db()
            self.assertEqual(config.custom_instructions, suggestion)
        finally:
            resume.file.delete(save=False)

    def test_retry_resume_instruction_suggestion_uses_latest_extracted_resume(self):
        from chat.models import ProfessionalResume
        self.client.force_login(self.user)
        resume = ProfessionalResume.objects.create(
            profile=self.profile,
            file=self._upload(),
            extracted_text='SUMMARY\nUpdated security engineer with cloud incident response experience.\nSKILLS\nKubernetes, Incident Response',
        )
        try:
            response = self.client.post(reverse('professional_ai_instruction_suggestion'))
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertIn('Updated security engineer', payload['suggestion'])
            self.assertIn('Kubernetes, Incident Response', payload['suggestion'])
        finally:
            resume.file.delete(save=False)

    def test_retry_resume_instruction_suggestion_requires_resume(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('professional_ai_instruction_suggestion'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('Upload a resume', response.json()['error'])

    def test_portfolio_chat_start_returns_and_saves_automatic_welcome(self):
        from chat.models import ChatMessage, ProfessionalAIConfig
        self.profile.portfolio_theme = 'volume_one'
        self.profile.save(update_fields=['portfolio_theme'])
        config = ProfessionalAIConfig.objects.create(
            profile=self.profile,
            assistant_name='Portfolio Assistant',
            welcome_message='Hello! Ask me about my design experience.',
        )
        response = self.client.post(
            reverse('start_profile_ai_chat'),
            data=json.dumps({'slug': self.profile.username_slug}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['welcome'])
        self.assertEqual(payload['sender_name'], config.assistant_name)
        self.assertEqual(payload['message'], config.welcome_message)
        conversation = Conversation.objects.get(buyer_token=payload['conversation_id'])
        welcome = ChatMessage.objects.get(conversation=conversation)
        self.assertEqual(welcome.sender_type, 'ai')
        self.assertEqual(welcome.content, config.welcome_message)
        portfolio_page = self.client.get(reverse('public_profile', kwargs={'username_slug': self.profile.username_slug}))
        self.assertEqual(portfolio_page.status_code, 200)
        self.assertContains(portfolio_page, 'id="ai-chat-floating"')
        self.assertContains(portfolio_page, 'function showEmpty(show)')
        self.assertContains(portfolio_page, 'showEmpty(false);')
        self.assertNotContains(portfolio_page, 'hideEmpty();')

    def test_resume_intent_matching_handles_broad_paraphrases_by_section(self):
        from chat.ai_assistant import _professional_resume_answer
        cases = [
            ('What skills or technologies do you work with?', 'Skills and strengths', 'Figma, User Research'),
            ('What are you good at?', 'Skills and strengths', 'Figma, User Research'),
            ('Tell me about your career so far.', 'Professional experience', 'Senior Product Designer'),
            ('What kind of work have you done?', 'Professional experience', 'UX Designer, Bright Apps'),
            ('What have you built?', 'Projects', 'Bank Onboarding Redesign'),
            ('Can you show me some of your work?', 'Projects', 'Bank Onboarding Redesign'),
            ('Where did you study?', 'Education and qualifications', 'University of London'),
            ('Tell me about yourself.', 'Profile summary', 'Product designer with 6 years'),
        ]
        for question, label, expected in cases:
            with self.subTest(question=question):
                answer = _professional_resume_answer(self.SAMPLE_RESUME, question)
                self.assertIn(label, answer)
                self.assertIn(expected, answer)

    def test_resume_intent_matching_does_not_guess_when_requested_section_is_missing(self):
        from chat.ai_assistant import _professional_resume_answer
        answer = _professional_resume_answer('SKILLS\nPython, Django', 'Where did you study?')
        self.assertIsNone(answer)

    def test_heuristic_parser_populates_all_profile_fields(self):
        from accounts.resume_import import parse_resume_fields
        fields = parse_resume_fields(self.SAMPLE_RESUME)
        self.assertEqual(fields['first_name'], 'Ada')
        self.assertEqual(fields['last_name'], 'Lovelace')
        self.assertEqual(fields['display_name'], 'Ada Lovelace')
        self.assertIn('fintech onboarding', fields['bio'])
        self.assertEqual(fields['skills'], ['Figma', 'User Research', 'Prototyping', 'Design Systems'])
        self.assertEqual(fields['experience'][0], 'Senior Product Designer, Acme Bank (2021-Present)')
        self.assertEqual(fields['portfolio_projects'], [{
            'title': 'Bank Onboarding Redesign',
            'url': 'https://example.com/onboarding',
            'description': 'Led end-to-end redesign.',
        }])
        self.assertEqual(fields['website'], 'https://adadesigns.com')
        self.assertEqual(fields['twitter'], 'ada_designs')
        self.assertEqual(fields['instagram'], 'ada.designs')

    def test_import_fills_edit_form_without_saving_until_profile_saved(self):
        from accounts.resume_import import parse_resume_fields
        self.client.force_login(self.user)
        with patch('accounts.resume_import.extract_resume_text', return_value=(self.SAMPLE_RESUME, None)):
            response = self.client.post(reverse('edit_profile'), {'action': 'import_resume', 'resume': self._upload()})
        self.assertRedirects(response, reverse('edit_profile'))

        self.profile.refresh_from_db()
        self.assertEqual(self.profile.display_name, 'Old Name')
        resume = self.profile.professional_resume
        self.assertEqual(resume.extracted_text, self.SAMPLE_RESUME)

        edit_response = self.client.get(reverse('edit_profile'))
        self.assertContains(edit_response, 'Import from your resume')
        self.assertContains(edit_response, 'Ada Lovelace')
        self.assertContains(edit_response, 'value="Figma"')
        self.assertContains(edit_response, 'Senior Product Designer, Acme Bank (2021-Present)')
        self.assertContains(edit_response, 'value="Bank Onboarding Redesign"')
        self.assertContains(edit_response, 'https://adadesigns.com')

        parsed = parse_resume_fields(self.SAMPLE_RESUME)
        data = {
            'professional_items_submitted': '1',
            'first_name': parsed['first_name'],
            'last_name': parsed['last_name'],
            'display_name': parsed['display_name'],
            'username_slug': self.profile.username_slug,
            'profile_type': 'portfolio',
            'bio': parsed['bio'],
            'skills': '',
            'experience': '',
            'portfolio_projects': '',
            'website': parsed['website'],
            'twitter': parsed['twitter'],
            'instagram': parsed['instagram'],
            'skill_item': parsed['skills'],
            'experience_item': parsed['experience'],
            'project_title': [item['title'] for item in parsed['portfolio_projects']],
            'project_url': [item['url'] for item in parsed['portfolio_projects']],
            'project_description': [item['description'] for item in parsed['portfolio_projects']],
        }
        save_response = self.client.post(reverse('edit_profile'), data)
        self.assertRedirects(save_response, reverse('dashboard'))
        self.profile.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Ada')
        self.assertEqual(self.user.last_name, 'Lovelace')
        self.assertEqual(self.profile.display_name, 'Ada Lovelace')
        self.assertIn('fintech onboarding', self.profile.bio)
        self.assertEqual(self.profile.skills, 'Figma\nUser Research\nPrototyping\nDesign Systems')
        self.assertEqual(self.profile.experience.splitlines()[0], 'Senior Product Designer, Acme Bank (2021-Present)')
        self.assertEqual(
            self.profile.portfolio_projects,
            'Bank Onboarding Redesign|https://example.com/onboarding|Led end-to-end redesign.',
        )
        self.assertEqual(self.profile.website, 'https://adadesigns.com')
        self.assertEqual(self.profile.twitter, 'ada_designs')
        resume.file.delete(save=False)

    def test_seller_cannot_import_resume(self):
        from chat.models import ProfessionalResume
        seller = User.objects.create_user(username='resume_seller', password='test-password')
        self.client.force_login(seller)
        with patch('accounts.resume_import.extract_resume_text', return_value=(self.SAMPLE_RESUME, None)) as extract:
            response = self.client.post(reverse('edit_profile'), {'action': 'import_resume', 'resume': self._upload()})
        self.assertRedirects(response, reverse('edit_profile'))
        extract.assert_not_called()
        self.assertFalse(ProfessionalResume.objects.filter(profile=seller.profile).exists())

    def test_import_rejects_non_pdf_resume(self):
        from chat.models import ProfessionalResume
        self.client.force_login(self.user)
        response = self.client.post(reverse('edit_profile'), {
            'action': 'import_resume',
            'resume': self._upload(name='resume.txt', content=b'hello', content_type='text/plain'),
        })
        self.assertRedirects(response, reverse('edit_profile'))
        self.assertFalse(ProfessionalResume.objects.filter(profile=self.profile).exists())

    def test_ai_parser_uses_saved_gemini_key_when_configured(self):
        from accounts.resume_import import parse_resume_fields
        from chat.credentials import encrypt_gemini_api_key
        from chat.models import ProfessionalAIConfig
        config, _ = ProfessionalAIConfig.objects.get_or_create(profile=self.profile)
        config.gemini_api_key_encrypted = encrypt_gemini_api_key('test-gemini-key')
        config.save()
        ai_payload = {
            'candidates': [{'content': {'parts': [{'text': json.dumps({
                'first_name': 'Ada',
                'last_name': 'Lovelace',
                'display_name': 'Ada Lovelace',
                'bio': 'AI-written summary.',
                'skills': ['AI Skill'],
                'experience': ['AI experience entry'],
                'projects': [{'title': 'AI Project', 'url': 'https://example.com/ai', 'description': 'AI description'}],
                'website': 'https://adadesigns.com',
                'twitter': '',
                'instagram': '',
            })}]}}],
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(ai_payload).encode()

        with patch('accounts.resume_import.urllib.request.urlopen', return_value=FakeResponse()):
            fields = parse_resume_fields(self.SAMPLE_RESUME, self.profile)
        self.assertEqual(fields['bio'], 'AI-written summary.')
        self.assertEqual(fields['skills'], ['AI Skill'])
        self.assertEqual(fields['portfolio_projects'][0]['title'], 'AI Project')
