from decimal import Decimal
from datetime import timedelta

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from accounts.models import UserNotification
from products.models import Order, Product
from .ad_views import confirm_ad_payment
from .models import (
    AdCampaign, AdCampaignEvent, AdInteraction, AdvertisingPackage, AdvertisingPlacement, AdvertisingPayment,
    CommissionRule, FinancialLedgerEntry, StripePayment, PaystackPayment,
    SellerPayoutAccount, PaystackSettlement,
    SellerAdBalanceEntry, SellerPayoutChangeRequest, Subscription, SubscriptionEvent, SubscriptionInvoice,
    SubscriptionPayment, SubscriptionPlan,
)
from .subscriptions import process_subscription_maintenance
from .views import _confirm_stripe_marketplace_payment, _minor_units
from .commission import resolve_commission


class AdvertisingPaymentTests(TestCase):
    def setUp(self):
        self.seller_user = User.objects.create_user(username='ad-seller', email='seller@example.com', password='test-password')
        self.seller = self.seller_user.profile
        self.product = Product.objects.create(profile=self.seller, title='Campaign product', description='Test', price=Decimal('25.00'), currency='NGN')
        self.placement = AdvertisingPlacement.objects.create(slug='homepage-test', name='Homepage test')
        self.package = AdvertisingPackage.objects.create(name='Week', duration_days=7, price=Decimal('10000.00'), currency='NGN')
        self.campaign = AdCampaign.objects.create(
            seller=self.seller, placement=self.placement, package=self.package, product=self.product,
            object_type='product', name='Launch campaign', price_snapshot=Decimal('10000.00'), currency='NGN',
        )
        self.payment = AdvertisingPayment.objects.create(
            campaign=self.campaign, reference='ad-ref-001', amount=Decimal('10000.00'), currency='NGN',
        )

    def verified_ad_payment(self, **overrides):
        verified = {
            'status': 'success', 'reference': self.payment.reference,
            'amount': _minor_units(self.payment.amount, self.payment.currency),
            'currency': self.payment.currency, 'id': 'gateway-1',
            'metadata': {'purpose': 'advertising_campaign', 'campaign_id': str(self.campaign.pk)},
        }
        verified.update(overrides)
        return verified

    def test_verified_ad_payment_records_revenue_once_and_queues_review(self):
        self.assertIsNotNone(confirm_ad_payment(self.payment.reference, self.verified_ad_payment()))
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'pending_review')
        self.assertEqual(FinancialLedgerEntry.objects.filter(advertising_payment=self.payment).count(), 1)
        confirm_ad_payment(self.payment.reference, self.verified_ad_payment())
        self.assertEqual(FinancialLedgerEntry.objects.filter(advertising_payment=self.payment).count(), 1)

    def test_ad_payment_rejects_amount_or_currency_mismatch(self):
        self.assertIsNone(confirm_ad_payment(self.payment.reference, self.verified_ad_payment(amount=1)))
        self.assertIsNone(confirm_ad_payment(self.payment.reference, self.verified_ad_payment(currency='USD')))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'initialized')

    def test_seller_cannot_access_another_sellers_campaign_payment(self):
        other = User.objects.create_user(username='other-seller', password='test-password')
        self.client.force_login(other)
        response = self.client.post(reverse('seller_ad_campaign_pay', args=[self.campaign.pk]))
        self.assertEqual(response.status_code, 404)

    def test_campaign_creation_uses_package_price_not_browser_submitted_price(self):
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaigns'), {
            'name': 'New promotion', 'object_type': 'product', 'product': self.product.pk,
            'placement': self.placement.pk, 'package': self.package.pk,
            'price': '0.01', 'objective': 'launch',
        })
        self.assertRedirects(response, reverse('seller_ad_campaigns'))
        created = AdCampaign.objects.get(name='New promotion')
        self.assertEqual(created.price_snapshot, Decimal('10000.00'))
        campaign_page = self.client.get(response.url)
        self.assertContains(campaign_page, 'New promotion')
        self.assertContains(campaign_page, reverse('seller_ad_campaign_pay', args=[created.pk]))

    def test_campaign_creation_keeps_requested_future_start(self):
        requested_start = timezone.now() + timedelta(days=3)
        self.client.force_login(self.seller_user)
        self.client.post(reverse('seller_ad_campaigns'), {
            'name': 'Scheduled promotion', 'object_type': 'product', 'product': self.product.pk,
            'placement': self.placement.pk, 'package': self.package.pk,
            'scheduled_start': timezone.localtime(requested_start).strftime('%Y-%m-%dT%H:%M'),
        })
        campaign = AdCampaign.objects.get(name='Scheduled promotion')
        self.assertAlmostEqual(campaign.scheduled_start.timestamp(), requested_start.replace(second=0, microsecond=0).timestamp(), delta=60)

    def create_unpaid_campaign(self, **overrides):
        values = {
            'seller': self.seller, 'placement': self.placement, 'package': self.package,
            'product': self.product, 'object_type': 'product', 'name': 'Unpaid promotion',
            'price_snapshot': Decimal('10000.00'), 'currency': 'NGN',
        }
        values.update(overrides)
        return AdCampaign.objects.create(**values)

    def test_seller_can_view_campaign_details_but_not_another_sellers(self):
        self.client.force_login(self.seller_user)
        response = self.client.get(reverse('seller_ad_campaign_detail', args=[self.campaign.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Launch campaign')
        self.assertContains(response, 'Payment history')

        other = User.objects.create_user(username='other-ad-seller', password='test-password')
        self.client.force_login(other)
        response = self.client.get(reverse('seller_ad_campaign_detail', args=[self.campaign.pk]))
        self.assertEqual(response.status_code, 404)

    def test_seller_can_edit_unpaid_campaign_and_package_snapshot(self):
        campaign = self.create_unpaid_campaign()
        larger_package = AdvertisingPackage.objects.create(
            name='Two weeks', duration_days=14, price=Decimal('20000.00'), currency='NGN',
        )
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaign_edit', args=[campaign.pk]), {
            'name': 'Updated promotion', 'object_type': 'product', 'product': self.product.pk,
            'placement': self.placement.pk, 'package': larger_package.pk,
            'objective': 'More discovery', 'scheduled_start': '',
        })
        self.assertRedirects(response, reverse('seller_ad_campaign_detail', args=[campaign.pk]))
        campaign.refresh_from_db()
        self.assertEqual(campaign.name, 'Updated promotion')
        self.assertEqual(campaign.package, larger_package)
        self.assertEqual(campaign.price_snapshot, Decimal('20000.00'))
        self.assertEqual(campaign.scheduled_end - campaign.scheduled_start, timedelta(days=14))
        self.assertTrue(campaign.events.filter(event_type='seller_edited').exists())

    def test_seller_can_stop_running_campaign(self):
        self.campaign.status = 'approved'
        self.campaign.save(update_fields=['status'])
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaign_stop', args=[self.campaign.pk]))
        self.assertRedirects(response, reverse('seller_ad_campaign_detail', args=[self.campaign.pk]))
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'paused')
        self.assertTrue(self.campaign.events.filter(event_type='seller_stopped').exists())

    def test_seller_can_delete_unpaid_campaign_and_events(self):
        campaign = self.create_unpaid_campaign()
        AdCampaignEvent.objects.create(
            campaign=campaign, actor=self.seller_user, event_type='created',
            new_status='pending_payment',
        )
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaign_delete', args=[campaign.pk]))
        self.assertRedirects(response, reverse('seller_ad_campaigns'))
        self.assertFalse(AdCampaign.objects.filter(pk=campaign.pk).exists())
        self.assertFalse(AdCampaignEvent.objects.filter(campaign_id=campaign.pk).exists())

    def test_seller_cannot_delete_campaign_with_payment_history(self):
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaign_delete', args=[self.campaign.pk]))
        self.assertRedirects(response, reverse('seller_ad_campaign_detail', args=[self.campaign.pk]))
        self.assertTrue(AdCampaign.objects.filter(pk=self.campaign.pk).exists())


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class SubscriptionMaintenanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='subscription-seller',
            email='subscription@example.com',
            password='test-password',
        )
        self.seller = self.user.profile
        self.plan = SubscriptionPlan.objects.create(
            name='Maintenance plan',
            slug='maintenance-plan',
            monthly_price=Decimal('5000.00'),
            annual_price=Decimal('50000.00'),
            currency='NGN',
        )

    def make_subscription(self, *, status='active', period_end=None, **overrides):
        values = {
            'seller': self.seller,
            'plan': self.plan,
            'billing_interval': 'monthly',
            'status': status,
            'price': Decimal('5000.00'),
            'currency': 'NGN',
            'commission_percent': Decimal('2.00'),
            'current_period_start': timezone.now() - timedelta(days=30),
            'current_period_end': period_end or timezone.now() + timedelta(days=30),
        }
        values.update(overrides)
        return Subscription.objects.create(**values)

    def test_sends_seven_day_reminder_and_creates_due_invoice_once(self):
        now = timezone.now()
        period_end = now + timedelta(days=6)
        subscription = self.make_subscription(period_end=period_end)

        first_run = process_subscription_maintenance(now=now)
        second_run = process_subscription_maintenance(now=now)

        self.assertEqual(first_run['reminders'], 1)
        self.assertEqual(second_run['reminders'], 0)
        self.assertEqual(
            SubscriptionEvent.objects.filter(
                subscription=subscription,
                event_type='renewal_reminder_7_days',
            ).count(),
            1,
        )
        invoice = SubscriptionInvoice.objects.get(subscription=subscription, status='open')
        self.assertEqual(invoice.due_at, period_end)
        self.assertEqual(UserNotification.objects.filter(user=self.user).count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_starts_seven_day_grace_and_expires_after_deadline(self):
        now = timezone.now()
        period_end = now - timedelta(hours=1)
        subscription = self.make_subscription(period_end=period_end)

        started = process_subscription_maintenance(now=now)
        subscription.refresh_from_db()
        self.seller.refresh_from_db()
        self.assertEqual(started['grace_started'], 1)
        self.assertEqual(subscription.status, 'grace_period')
        self.assertEqual(subscription.grace_period_ends_at, period_end + timedelta(days=7))
        self.assertTrue(self.seller.has_paid_plan())

        expired = process_subscription_maintenance(
            now=subscription.grace_period_ends_at + timedelta(seconds=1),
        )
        subscription.refresh_from_db()
        self.seller.refresh_from_db()
        self.assertEqual(expired['expired'], 1)
        self.assertEqual(subscription.status, 'expired')
        self.assertFalse(self.seller.has_paid_plan())
        self.assertTrue(
            SubscriptionEvent.objects.filter(
                subscription=subscription,
                event_type='expired',
            ).exists()
        )

    def test_sends_one_day_reminder_without_late_seven_day_reminder(self):
        now = timezone.now()
        subscription = self.make_subscription(period_end=now + timedelta(hours=20))

        result = process_subscription_maintenance(now=now)

        self.assertEqual(result['reminders'], 1)
        self.assertTrue(subscription.events.filter(event_type='renewal_reminder_1_day').exists())
        self.assertFalse(subscription.events.filter(event_type='renewal_reminder_7_days').exists())

    @override_settings(PAYSTACK_SECRET_KEY='sk_test')
    @patch('payments.views._paystack_request')
    def test_scheduler_disables_legacy_automatic_renewal(self, paystack_request):
        subscription = self.make_subscription(
            automatic_renewal=True,
            provider_subscription_reference='SUB_legacy',
        )
        self.seller.paystack_email_token = 'legacy-email-token'
        self.seller.save(update_fields=['paystack_email_token'])

        result = process_subscription_maintenance()

        self.assertEqual(result['errors'], 0)
        self.assertEqual(paystack_request.call_args.args[0], '/subscription/disable')
        subscription.refresh_from_db()
        self.assertFalse(subscription.automatic_renewal)
        self.assertEqual(subscription.status, 'cancel_at_period_end')
        self.assertTrue(subscription.events.filter(event_type='legacy_renewal_disabled').exists())


class SubscriptionInvoiceReceiptTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='invoice-seller',
            email='invoice@example.com',
            password='test-password',
        )
        self.seller = self.user.profile
        self.plan = SubscriptionPlan.objects.create(
            name='Invoice plan',
            slug='invoice-plan',
            monthly_price=Decimal('5000.00'),
            currency='NGN',
        )
        self.subscription = Subscription.objects.create(
            seller=self.seller,
            plan=self.plan,
            billing_interval='monthly',
            status='active',
            price=Decimal('5000.00'),
            currency='NGN',
            commission_percent=Decimal('2.00'),
            current_period_start=timezone.now(),
            current_period_end=timezone.now() + timedelta(days=30),
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            seller=self.seller,
            amount=Decimal('5000.00'),
            currency='NGN',
            reference='sub-invoice-receipt',
        )
        self.invoice = SubscriptionInvoice.objects.create(
            invoice_number='LH-SUB-TEST-RECEIPT',
            seller=self.seller,
            subscription=self.subscription,
            payment=self.payment,
            amount=Decimal('5000.00'),
            currency='NGN',
            status='open',
            line_items=[{
                'description': 'Invoice plan (Monthly)',
                'amount': '5000.00',
                'currency': 'NGN',
            }],
        )

    def test_seller_can_view_invoice_before_payment_but_not_receipt(self):
        self.client.force_login(self.user)
        invoice_response = self.client.get(
            reverse('subscription_invoice', args=[self.invoice.pk]),
        )
        receipt_response = self.client.get(
            reverse('subscription_receipt', args=[self.invoice.pk]),
        )

        self.assertEqual(invoice_response.status_code, 200)
        self.assertContains(invoice_response, self.invoice.invoice_number)
        self.assertContains(invoice_response, 'Print / Save PDF')
        self.assertEqual(receipt_response.status_code, 404)

    def test_paid_invoice_has_receipt_and_is_private_to_its_seller(self):
        self.payment.status = 'success'
        self.payment.paid_at = timezone.now()
        self.payment.provider_reference = 'gateway-transaction'
        self.payment.save(update_fields=['status', 'paid_at', 'provider_reference'])
        self.invoice.status = 'paid'
        self.invoice.paid_at = self.payment.paid_at
        self.invoice.save(update_fields=['status', 'paid_at'])

        self.client.force_login(self.user)
        response = self.client.get(
            reverse('subscription_receipt', args=[self.invoice.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Subscription payment receipt')
        self.assertContains(response, 'gateway-transaction')

        other_user = User.objects.create_user(
            username='other-invoice-seller',
            password='test-password',
        )
        self.client.force_login(other_user)
        invoice_response = self.client.get(
            reverse('subscription_invoice', args=[self.invoice.pk]),
        )
        receipt_response = self.client.get(
            reverse('subscription_receipt', args=[self.invoice.pk]),
        )
        self.assertEqual(invoice_response.status_code, 404)
        self.assertEqual(receipt_response.status_code, 404)


class MarketplaceFinancialRecordTests(TestCase):
    def test_commission_rule_uses_priority_then_specificity(self):
        seller = User.objects.create_user(username='commission-seller', password='test-password').profile
        product = Product.objects.create(profile=seller, title='Rule product', description='Test', price=Decimal('50.00'), currency='NGN', category='clothing')
        general = CommissionRule.objects.create(currency='NGN', commission_percent=Decimal('3'), priority=5)
        specific = CommissionRule.objects.create(currency='NGN', product_category='clothing', commission_percent=Decimal('7'), priority=5)
        resolved = resolve_commission(product, 'NGN', 'NG')
        self.assertEqual(resolved['percent'], Decimal('7'))
        self.assertEqual(resolved['rule_id'], specific.pk)
        self.assertNotEqual(resolved['rule_id'], general.pk)

    def test_stripe_marketplace_financial_ledger_is_idempotent(self):
        seller = User.objects.create_user(username='stripe-seller', password='test-password').profile
        product = Product.objects.create(profile=seller, title='USD product', description='Test', price=Decimal('40.00'), currency='USD')
        order = Order.objects.create(product=product, buyer_name='Buyer', buyer_email='buyer@example.com', amount_paid=Decimal('40.00'), currency='USD', is_paid=True, stripe_session_id='cs_test_001')
        payment = StripePayment.objects.create(
            order=order, reference='stripe-ref-001', checkout_session_id='cs_test_001',
            currency='USD', gross_amount=Decimal('40.00'), commission_percent_snapshot=Decimal('5'),
            platform_commission=Decimal('2.00'), seller_amount=Decimal('38.00'),
        )
        session = {'id': 'cs_test_001', 'payment_intent': 'pi_test_001'}
        _confirm_stripe_marketplace_payment(order, session)
        _confirm_stripe_marketplace_payment(order, session)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'success')
        self.assertEqual(FinancialLedgerEntry.objects.filter(stripe_payment=payment).count(), 3)

    def test_financial_ledger_rows_cannot_be_changed_or_deleted(self):
        seller = User.objects.create_user(username='ledger-seller', password='test-password').profile
        entry = FinancialLedgerEntry.objects.create(seller=seller, kind='adjustment', amount=Decimal('10'), currency='NGN', reference='ledger-immutable-001', description='test adjustment')
        entry.amount = Decimal('1')
        with self.assertRaises(ValidationError):
            entry.save()
        with self.assertRaises(ValidationError):
            entry.delete()

    @patch('payments.settlements.paystack_request')
    def test_settlement_sync_attaches_matching_seller_payment_references(self, provider_request):
        seller = User.objects.create_user(username='settlement-seller', password='test-password').profile
        product = Product.objects.create(profile=seller, title='Settled item', description='Test', price=Decimal('50.00'), currency='NGN')
        order = Order.objects.create(product=product, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=Decimal('50.00'), currency='NGN', is_paid=True)
        payment = PaystackPayment.objects.create(order=order, reference='settlement-reference-1', currency='NGN', gross_amount=Decimal('50.00'), status='success', seller_amount=Decimal('47.50'))
        payout_account = SellerPayoutAccount.objects.create(seller=seller, bank_code='044', currency='NGN', paystack_subaccount_id=12345, subaccount_code='ACCT_seller')
        provider_request.side_effect = [
            [{'id': 777, 'status': 'success', 'currency': 'NGN', 'total_amount': 4900, 'effective_amount': 4800, 'total_fees': 100, 'total_processed': 4900, 'settlement_date': '2026-11-20T00:00:00Z'}],
            [{'reference': 'settlement-reference-1', 'amount': 5000}],
        ]
        from .settlements import sync_seller_settlements
        self.assertEqual(sync_seller_settlements(payout_account), 1)
        payment.refresh_from_db()
        settlement = PaystackSettlement.objects.get(payout_account=payout_account, provider_settlement_id='777')
        self.assertEqual(payment.settlement_id, settlement.pk)
        self.assertEqual(settlement.status, 'success')
        self.assertEqual(settlement.effective_amount, Decimal('48.00'))
        self.assertEqual(provider_request.call_count, 2)

    def test_payout_account_requires_all_ready_states(self):
        seller = User.objects.create_user(username='readiness-seller', password='test-password').profile
        payout_account = SellerPayoutAccount.objects.create(seller=seller, bank_code='044', subaccount_code='ACCT_seller')
        self.assertFalse(payout_account.payment_ready)
        payout_account.onboarding_status = 'active'
        payout_account.provider_status = 'active'
        payout_account.subaccount_status = 'active'
        payout_account.is_active = True
        payout_account.is_verified = True
        payout_account.save()
        self.assertTrue(payout_account.payment_ready)

    @patch('payments.payout_services.create_subaccount', side_effect=TimeoutError('request timed out'))
    @patch('payments.payout_services.resolve_bank_account', return_value={'account_name': 'Test Seller', 'bank_name': 'Access Bank'})
    def test_subaccount_timeout_is_uncertain_and_cannot_be_retried_blindly(self, _resolve, create_subaccount):
        from cryptography.fernet import Fernet
        from django.test import override_settings
        from .paystack import encrypt_account_number
        from .payout_services import create_seller_subaccount
        seller = User.objects.create_user(username='timeout-seller', password='test-password').profile
        key = Fernet.generate_key().decode()
        with override_settings(PAYSTACK_ENCRYPTION_KEY=key):
            account = SellerPayoutAccount.objects.create(
                seller=seller, business_name='Timeout Store', bank_code='044', bank_name='Access Bank',
                account_name='Test Seller', account_number_encrypted=encrypt_account_number('1234567890'),
                account_number_last4='7890', onboarding_status='bank_verified',
            )
            with self.assertRaises(TimeoutError):
                create_seller_subaccount(account)
            account.refresh_from_db()
            self.assertEqual(account.onboarding_status, 'admin_review')
            self.assertEqual(account.creation_attempts.get().status, 'uncertain')
            with self.assertRaisesRegex(ValueError, 'reconciliation is required'):
                create_seller_subaccount(account)
        create_subaccount.assert_called_once()

    @patch('payments.payout_services.update_subaccount', return_value={'subaccount_code': 'ACCT_change', 'active': True})
    @patch('payments.payout_services.resolve_bank_account', return_value={'account_name': 'New Seller Name', 'bank_name': 'New Bank'})
    def test_approved_bank_change_updates_provider_and_preserves_masked_history(self, _resolve, update_subaccount):
        from cryptography.fernet import Fernet
        from django.test import override_settings
        from .paystack import encrypt_account_number
        from .payout_services import apply_bank_change
        seller = User.objects.create_user(username='bank-change-seller', password='test-password').profile
        with override_settings(PAYSTACK_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            account = SellerPayoutAccount.objects.create(
                seller=seller, business_name='Change Store', country_code='NG', currency='NGN',
                bank_code='044', bank_name='Access Bank', account_name='Old Seller Name',
                account_number_encrypted=encrypt_account_number('1234567890'), account_number_last4='7890',
                subaccount_code='ACCT_change', paystack_subaccount_id=123,
                status='verified', onboarding_status='active', provider_status='active',
                subaccount_status='active', is_active=True, is_verified=True,
            )
            change = SellerPayoutChangeRequest.objects.create(
                payout_account=account, requested_by=seller.user, bank_code='001', bank_name='New Bank',
                currency='NGN', account_number_encrypted=encrypt_account_number('1098765432'),
                account_number_last4='5432', resolved_account_name='New Seller Name', status='approved',
            )
            updated = apply_bank_change(change, actor=seller.user)
            self.assertEqual(updated.account_number_last4, '5432')
            self.assertEqual(updated.bank_name, 'New Bank')
            self.assertEqual(change.__class__.objects.get(pk=change.pk).status, 'applied')
            history = updated.history.get(action='bank_change_applied')
            self.assertEqual(history.old_account_last4, '7890')
            self.assertEqual(history.new_account_last4, '5432')
        update_subaccount.assert_called_once()
        self.assertEqual(update_subaccount.call_args.args[0], 'ACCT_change')


class PlatformFinancialRoleTests(TestCase):
    def test_subaccount_admin_dashboard_renders(self):
        admin_user = User.objects.create_superuser(username='finance-admin', email='finance@example.com', password='test-password')
        seller = User.objects.create_user(username='payout-seller', password='test-password').profile
        from .models import SellerPayoutAccount
        SellerPayoutAccount.objects.create(
            seller=seller, business_name='Payout Store', bank_code='044', bank_name='Access Bank',
            account_name='Payout Seller', account_number_last4='1234', onboarding_status='bank_verified',
        )
        self.client.force_login(admin_user)
        response = self.client.get(reverse('custom_platform_subaccounts'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Seller payment accounts')
        self.assertContains(response, 'Payout Store')

    def test_ad_manager_can_view_administration_but_not_finance(self):
        user = User.objects.create_user(username='ad-manager', password='test-password', is_staff=True)
        permission = Permission.objects.get(content_type__app_label='payments', codename='manage_advertising')
        user.user_permissions.add(permission)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('custom_platform_ads')).status_code, 200)
        self.assertEqual(self.client.get(reverse('custom_platform_payments')).status_code, 403)


class SearchAdvertisingTests(TestCase):
    def setUp(self):
        self.seller_user = User.objects.create_user(
            username='search-ad-seller',
            email='search-ad-seller@example.com',
            password='test-password',
        )
        self.seller = self.seller_user.profile
        self.product = Product.objects.create(
            profile=self.seller,
            title='Leather running shoes',
            description='Comfortable shoes for everyday use',
            category='fashion_apparel',
            currency='NGN',
        )
        self.visitor = User.objects.create_user(
            username='search-ad-visitor',
            email='search-ad-visitor@example.com',
            password='test-password',
        )
        self.placement, _ = AdvertisingPlacement.objects.update_or_create(
            slug='product_search',
            defaults={
                'name': 'Product search results',
                'description': 'Keyword-targeted sponsored products.',
                'is_active': True,
                'requires_moderation': True,
            },
        )
        self.package = AdvertisingPackage.objects.create(
            name='Search duration',
            duration_days=7,
            price=Decimal('10000.00'),
            currency='NGN',
        )

    def make_search_campaign(self, **overrides):
        values = {
            'seller': self.seller,
            'placement': self.placement,
            'package': self.package,
            'product': self.product,
            'object_type': AdCampaign.OBJECT_PRODUCT,
            'pricing_model': AdCampaign.PRICING_CPC,
            'name': 'Running shoes search ad',
            'target_keywords': ['running shoes'],
            'negative_keywords': ['used shoes'],
            'max_cpc': Decimal('10.00'),
            'campaign_budget': Decimal('20.00'),
            'price_snapshot': Decimal('20.00'),
            'currency': 'NGN',
            'status': 'approved',
            'scheduled_start': timezone.now() - timedelta(minutes=1),
            'scheduled_end': timezone.now() + timedelta(days=7),
            'approved_at': timezone.now(),
        }
        values.update(overrides)
        return AdCampaign.objects.create(**values)

    def add_ad_balance(self, amount):
        return SellerAdBalanceEntry.objects.create(
            seller=self.seller,
            reference=f'search-ad-balance-{SellerAdBalanceEntry.objects.count()}',
            entry_type='deposit',
            status='success',
            amount=Decimal(amount),
            currency='NGN',
            completed_at=timezone.now(),
        )

    def test_broad_keyword_match_honors_negative_phrases(self):
        from .ad_targeting import campaign_matches_search

        campaign = self.make_search_campaign()

        self.assertTrue(campaign_matches_search(campaign, 'best shoes for running'))
        self.assertFalse(campaign_matches_search(campaign, 'best used shoes for running'))
        self.assertFalse(campaign_matches_search(campaign, 'winter coats'))

    def test_exact_phrase_and_broad_keyword_match_types(self):
        from .ad_targeting import campaign_matches_search

        campaign = self.make_search_campaign(negative_keywords=[])
        campaign.keyword_match_type = 'exact'
        self.assertTrue(campaign_matches_search(campaign, 'running shoes'))
        self.assertFalse(campaign_matches_search(campaign, 'best running shoes'))

        campaign.keyword_match_type = 'phrase'
        self.assertTrue(campaign_matches_search(campaign, 'best running shoes for men'))
        self.assertFalse(campaign_matches_search(campaign, 'shoes for running'))

        campaign.keyword_match_type = 'broad'
        self.assertTrue(campaign_matches_search(campaign, 'shoes for running'))

    def test_search_campaign_creation_saves_match_types(self):
        self.client.force_login(self.seller_user)
        self.client.post(reverse('seller_ad_campaigns'), {
            'name': 'Phrase search launch',
            'object_type': 'product',
            'product': self.product.pk,
            'placement': self.placement.pk,
            'package': self.package.pk,
            'target_keywords': 'running shoes',
            'negative_keywords': 'used shoes',
            'keyword_match_type': 'phrase',
            'negative_match_type': 'exact',
            'max_cpc': '20.00',
            'campaign_budget': '50.00',
        })
        campaign = AdCampaign.objects.get(name='Phrase search launch')
        self.assertEqual(campaign.keyword_match_type, 'phrase')
        self.assertEqual(campaign.negative_match_type, 'exact')

    def test_search_campaign_creation_rejects_bid_below_currency_minimum(self):
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaigns'), {
            'name': 'Below minimum search bid',
            'object_type': 'product',
            'product': self.product.pk,
            'placement': self.placement.pk,
            'package': self.package.pk,
            'target_keywords': 'running shoes',
            'max_cpc': '19.99',
            'campaign_budget': '50.00',
        })

        self.assertRedirects(response, reverse('seller_ad_campaigns'))
        self.assertFalse(AdCampaign.objects.filter(name='Below minimum search bid').exists())

    def test_search_campaign_edit_rejects_bid_below_currency_minimum(self):
        campaign = self.make_search_campaign(
            status='pending_payment',
            max_cpc=Decimal('20.00'),
            campaign_budget=Decimal('50.00'),
            price_snapshot=Decimal('50.00'),
        )
        self.client.force_login(self.seller_user)

        response = self.client.post(reverse('seller_ad_campaign_edit', args=[campaign.pk]), {
            'name': campaign.name,
            'object_type': 'product',
            'product': self.product.pk,
            'placement': self.placement.pk,
            'package': self.package.pk,
            'scheduled_start': '',
            'objective': '',
            'target_keywords': 'running shoes',
            'negative_keywords': '',
            'keyword_match_type': 'broad',
            'negative_match_type': 'phrase',
            'max_cpc': '19.99',
            'campaign_budget': '50.00',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The minimum CPC bid is NGN 20.00.')
        campaign.refresh_from_db()
        self.assertEqual(campaign.max_cpc, Decimal('20.00'))

    def test_activation_rejects_existing_search_campaign_below_minimum(self):
        campaign = self.make_search_campaign(
            status='pending_payment',
            max_cpc=Decimal('19.00'),
            campaign_budget=Decimal('30.00'),
            price_snapshot=Decimal('30.00'),
        )
        self.add_ad_balance('30.00')
        self.client.force_login(self.seller_user)

        response = self.client.post(reverse('seller_ad_campaign_pay', args=[campaign.pk]))

        self.assertRedirects(response, reverse('seller_ad_campaign_edit', args=[campaign.pk]))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'pending_payment')

    def test_search_campaign_creation_and_activation_use_wallet_budget(self):
        self.client.force_login(self.seller_user)
        response = self.client.post(reverse('seller_ad_campaigns'), {
            'name': 'Search launch',
            'object_type': 'product',
            'product': self.product.pk,
            'placement': self.placement.pk,
            'package': self.package.pk,
            'target_keywords': 'running shoes\nleather sneakers',
            'negative_keywords': 'used shoes',
            'max_cpc': '20.00',
            'campaign_budget': '50.00',
        })
        self.assertRedirects(response, reverse('seller_ad_campaigns'))
        campaign = AdCampaign.objects.get(name='Search launch')
        self.assertEqual(campaign.pricing_model, AdCampaign.PRICING_CPC)
        self.assertEqual(campaign.target_keywords, ['running shoes', 'leather sneakers'])
        self.assertEqual(campaign.campaign_budget, Decimal('50.00'))
        self.assertEqual(campaign.price_snapshot, Decimal('50.00'))

        self.client.post(reverse('seller_ad_campaign_pay', args=[campaign.pk]))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'pending_payment')

        self.add_ad_balance('20.00')
        self.client.post(reverse('seller_ad_campaign_pay', args=[campaign.pk]))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'pending_review')
        self.assertFalse(campaign.payments.exists())
        self.assertTrue(campaign.events.filter(event_type='cpc_campaign_activated').exists())

    def test_search_result_cpc_clicks_are_deducted_once_and_stop_at_budget(self):
        campaign = self.make_search_campaign()
        self.add_ad_balance('30.00')
        self.client.force_login(self.visitor)

        response = self.client.get(reverse('explore_products'), {'q': 'best shoes for running'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item.pk for item in response.context['search_ad_campaigns']],
            [campaign.pk],
        )
        self.assertNotIn(
            self.product.pk,
            [product.pk for product in response.context['page_obj'].object_list],
        )
        self.assertContains(response, 'Sponsored search results')

        click_url = reverse('ad_click', args=[campaign.pk])
        self.client.get(click_url, REMOTE_ADDR='192.0.2.10', HTTP_USER_AGENT='Test browser')
        self.client.get(click_url, REMOTE_ADDR='192.0.2.11', HTTP_USER_AGENT='Test browser')
        campaign.refresh_from_db()

        self.assertEqual(campaign.clicks, 2)
        self.assertEqual(campaign.amount_spent, Decimal('20.00'))
        self.assertEqual(campaign.remaining_budget, Decimal('0.00'))
        self.assertEqual(
            SellerAdBalanceEntry.objects.filter(
                campaign=campaign,
                entry_type='campaign_charge',
                status='success',
            ).count(),
            2,
        )
        self.assertEqual(
            FinancialLedgerEntry.objects.filter(
                kind='advertising',
                metadata__campaign_id=campaign.pk,
            ).count(),
            2,
        )
        self.assertEqual(AdInteraction.objects.filter(campaign=campaign, kind='click').count(), 2)

        exhausted_response = self.client.get(
            reverse('explore_products'),
            {'q': 'best shoes for running'},
        )
        self.assertEqual(exhausted_response.context['search_ad_campaigns'], [])

    def test_search_ads_respect_category_and_are_not_repeated_in_organic_results(self):
        campaign = self.make_search_campaign()
        self.add_ad_balance('20.00')
        self.client.force_login(self.visitor)

        unrelated_category = self.client.get(reverse('explore_products'), {
            'q': 'running shoes',
            'category': 'beauty_personal_care',
        })
        self.assertEqual(unrelated_category.context['search_ad_campaigns'], [])

        matching_category = self.client.get(reverse('explore_products'), {
            'q': 'running shoes',
            'category': 'fashion_apparel',
        })
        self.assertEqual(
            [item.pk for item in matching_category.context['search_ad_campaigns']],
            [campaign.pk],
        )
        self.assertNotIn(
            self.product.pk,
            [product.pk for product in matching_category.context['page_obj'].object_list],
        )

    def test_search_campaign_page_does_not_show_ads_without_click_funds(self):
        campaign = self.make_search_campaign()

        response = self.client.get(reverse('explore_products'), {'q': 'best shoes for running'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['search_ad_campaigns'], [])
        self.assertEqual(campaign.clicks, 0)

    def test_store_search_campaigns_are_separate_from_product_search(self):
        self.seller.store_name = 'Alpha Perfume Store'
        self.seller.store_visible = True
        self.seller.save(update_fields=['store_name', 'store_visible'])
        placement, _ = AdvertisingPlacement.objects.update_or_create(
            slug='store_search',
            defaults={
                'name': 'Store search results',
                'description': 'Keyword-targeted sponsored stores.',
                'is_active': True,
                'requires_moderation': True,
            },
        )
        campaign = self.make_search_campaign(
            placement=placement,
            product=None,
            object_type=AdCampaign.OBJECT_STORE,
            name='Alpha perfume store campaign',
            target_keywords=['alpha perfume'],
            negative_keywords=[],
            campaign_budget=Decimal('20.00'),
            price_snapshot=Decimal('20.00'),
        )
        self.add_ad_balance('20.00')
        self.client.force_login(self.visitor)

        stores_response = self.client.get(reverse('explore_stores'), {'q': 'alpha perfume'})

        self.assertEqual(stores_response.status_code, 200)
        self.assertEqual(
            [item.pk for item in stores_response.context['search_ad_campaigns']],
            [campaign.pk],
        )
        self.assertNotIn(
            self.seller.pk,
            [store.pk for store in stores_response.context['page_obj'].object_list],
        )
        self.assertContains(stores_response, 'Sponsored search results')

        products_response = self.client.get(reverse('explore_products'), {'q': 'alpha perfume'})
        self.assertEqual(products_response.context['search_ad_campaigns'], [])

    def test_search_auction_uses_only_one_campaign_per_listing(self):
        from .ad_views import search_campaigns_for_query

        first_campaign = self.make_search_campaign(max_cpc=Decimal('5.00'))
        higher_bid_campaign = self.make_search_campaign(
            name='Higher bid for same product',
            max_cpc=Decimal('15.00'),
            campaign_budget=Decimal('30.00'),
            price_snapshot=Decimal('30.00'),
        )
        self.add_ad_balance('30.00')

        selected = search_campaigns_for_query('running shoes')

        self.assertEqual([campaign.pk for campaign in selected], [higher_bid_campaign.pk])
        self.assertNotEqual(first_campaign.pk, higher_bid_campaign.pk)
