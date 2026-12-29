from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from accounts.forms import AccountSettingsForm
from accounts.models import CustomDomain, EmailSubscriber
from payments.models import SubscriptionPlan

from chat.models import Conversation, ProfessionalAIConfig, ProfessionalResume

from products.models import Coupon, CouponUsage, Order, Product, Review, Testimonial
from payments.views import _confirm_paid_order


TEST_GEMINI_ENCRYPTION_KEY = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='


class FeatureTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='feature-owner', email='owner@example.com', password='test-password')
        self.profile = self.owner.profile
        self.buyer = User.objects.create_user(username='feature-buyer', email='buyer@example.com', password='test-password')
        self.product = Product.objects.create(profile=self.profile, title='Course', description='Course details', price=Decimal('50.00'))

    def enable_pro_plan(self):
        self.profile.subscription_status = 'active'
        self.profile.is_premium = True
        self.profile.save(update_fields=['subscription_status', 'is_premium'])

    def save_test_gemini_key(self, config, api_key='test-key'):
        from chat.credentials import encrypt_gemini_api_key
        config.gemini_api_key_encrypted = encrypt_gemini_api_key(api_key)
        config.save(update_fields=['gemini_api_key_encrypted'])

    def fake_gemini_reply(self, text):
        import json
        response_body = json.dumps({
            'candidates': [{'content': {'parts': [{'text': text}]}}],
        }).encode()
        response = patch('chat.ai_assistant.urllib.request.urlopen')
        mocked_request = response.start()
        mocked_request.return_value.__enter__.return_value.read.return_value = response_body
        self.addCleanup(response.stop)
        return mocked_request

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_subscriber_requires_consent_verifies_and_unsubscribes(self):
        from django.core.cache import cache
        cache.delete('feature:subscribe:127.0.0.1')
        self.profile.subscriber_form_enabled = True
        self.profile.save()
        response = self.client.post(reverse('subscribe', args=[self.profile.username_slug]), {'email': 'list@example.com'})
        self.assertRedirects(response, self.profile.get_public_url(), fetch_redirect_response=False)
        self.assertEqual(EmailSubscriber.objects.count(), 0)
        self.client.post(reverse('subscribe', args=[self.profile.username_slug]), {'email': 'list@example.com', 'consent': 'on'})
        subscriber = EmailSubscriber.objects.get()
        self.client.get(reverse('verify_subscriber', args=[subscriber.token]))
        subscriber.refresh_from_db()
        self.assertEqual(subscriber.status, 'active')
        self.assertTrue(subscriber.email_verified)
        self.client.get(reverse('unsubscribe', args=[subscriber.token]))
        subscriber.refresh_from_db()
        self.assertEqual(subscriber.status, 'unsubscribed')
        self.assertIsNotNone(subscriber.unsubscribed_at)

    def test_subscriber_export_and_remove_are_owner_scoped(self):
        item = EmailSubscriber.objects.create(profile=self.profile, email='sub@example.com')
        stranger = User.objects.create_user(username='stranger', password='test-password')
        self.client.force_login(stranger)
        response = self.client.get(reverse('export_subscribers'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'sub@example.com', response.content)
        response = self.client.post(reverse('remove_subscriber', args=[item.pk]))
        self.assertEqual(response.status_code, 404)
        item.refresh_from_db()
        self.assertEqual(item.status, 'pending')

    def test_coupon_percent_fixed_expiry_limit_products_and_minimum(self):
        pct = Coupon.objects.create(profile=self.profile, code='SAVE20', discount_type='percent', discount_value=20, max_uses=1)
        self.assertEqual(pct.calculate_discount(self.product, Decimal('50.00')), Decimal('10.00'))
        fixed = Coupon.objects.create(profile=self.profile, code='FIX5', discount_type='fixed', discount_value=5, minimum_purchase=10)
        self.assertEqual(fixed.calculate_discount(self.product, Decimal('50.00')), Decimal('5.00'))
        self.assertEqual(fixed.calculate_discount(self.product, Decimal('3.00')), None)
        fixed.expires_at = timezone.now() - timedelta(minutes=1)
        fixed.save()
        self.assertIsNone(fixed.calculate_discount(self.product, Decimal('50.00')))
        other = Product.objects.create(profile=self.profile, title='Other', description='Other product', price=10)
        pct.products.add(other)
        self.assertIsNone(pct.calculate_discount(self.product, Decimal('50.00')))

    def test_payment_confirmation_increments_coupon_usage_once(self):
        coupon = Coupon.objects.create(profile=self.profile, code='ONCE', discount_type='fixed', discount_value=5, max_uses=1)
        order = Order.objects.create(product=self.product, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=45, coupon=coupon, discount_amount=5)
        with patch('payments.views._send_order_confirmation_email'):
            _confirm_paid_order(order)
            _confirm_paid_order(order)
        order.refresh_from_db()
        coupon.refresh_from_db()
        self.assertTrue(order.is_paid)
        self.assertEqual(coupon.usage_count, 1)
        self.assertEqual(CouponUsage.objects.filter(order=order).count(), 1)

    def test_review_needs_authenticated_purchase_and_is_pending_approval(self):
        url = reverse('add_review', args=[self.product.pk])
        response = self.client.post(url, {'rating': 5, 'reviewer_name': 'Buyer', 'reviewer_email': 'buyer@example.com', 'comment': 'Good'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Review.objects.count(), 0)
        order = Order.objects.create(product=self.product, buyer=self.buyer, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=50, is_paid=True)
        self.client.force_login(self.buyer)
        response = self.client.post(url, {'rating': 5, 'reviewer_name': 'Forged', 'reviewer_email': 'fake@example.com', 'comment': '<b>Useful</b>'})
        self.assertEqual(response.status_code, 302)
        review = Review.objects.get(order=order)
        self.assertEqual(review.reviewer_email, 'buyer@example.com')
        self.assertTrue(review.is_verified_purchase)
        self.assertFalse(review.is_approved)
        self.assertEqual(self.product.review_count(), 0)

    def test_coupon_or_testimonial_records_are_owner_scoped(self):
        item = Testimonial.objects.create(profile=self.profile, author_name='A', quote='Quoted with permission')
        self.enable_pro_plan()
        stranger = User.objects.create_user(username='stranger2', password='test-password')
        stranger.profile.subscription_status = 'active'
        stranger.profile.is_premium = True
        stranger.profile.save(update_fields=['subscription_status', 'is_premium'])
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse('coupons')).status_code, 200)
        self.assertEqual(self.client.get(reverse('testimonials') + '?edit=' + str(item.pk)).status_code, 404)

    def test_product_create_edit_and_delete_popups_are_centralized_on_catalog_page(self):
        self.client.force_login(self.owner)
        catalog = self.client.get(reverse('manage_products'))
        self.assertEqual(catalog.status_code, 200)
        self.assertContains(catalog, 'id="product-form-modal"')
        self.assertContains(catalog, 'id="delete-product-modal"')
        self.assertNotContains(catalog, 'id="add-product-modal"')

        edit_page = self.client.get(reverse('edit_product', args=[self.product.pk]))
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, 'class="flex fixed inset-0')
        self.assertContains(edit_page, f'Edit Product: {self.product.title}')
        self.assertContains(edit_page, f'action="{reverse("edit_product", args=[self.product.pk])}"')
        self.assertNotContains(edit_page, 'Edit Product Section (inline)')

    def test_coupon_validation_endpoint_returns_server_price(self):
        self.enable_pro_plan()
        Coupon.objects.create(profile=self.profile, code='SAVE', discount_type='fixed', discount_value=7)
        response = self.client.post(reverse('coupon_validate', args=[self.product.pk]), {'coupon_code': 'save'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['currency'], self.product.currency)
        self.assertEqual(response.json()['discount'], '7.00')
        self.assertEqual(response.json()['total'], '43.00')

    @override_settings(STRIPE_SECRET_KEY='sk_test_configured')
    def test_coupon_checkout_uses_server_computed_amount(self):
        self.enable_pro_plan()
        self.client.force_login(self.buyer)
        coupon = Coupon.objects.create(profile=self.profile, code='TWENTY', discount_type='percent', discount_value=20)
        with patch('payments.views.stripe.checkout.Session.create') as stripe_session:
            stripe_session.return_value.id = 'cs_test_currency'
            stripe_session.return_value.url = 'https://checkout.test/start'
            response = self.client.post(reverse('checkout', args=[self.product.pk]), {
                'buyer_name': 'Buyer', 'buyer_email': 'buyer@example.com', 'coupon_code': 'twenty',
            })
        self.assertEqual(response.status_code, 303, response.url)
        order = Order.objects.get()
        self.assertEqual(order.amount_paid, Decimal('40.00'))
        self.assertEqual(order.discount_amount, Decimal('10.00'))
        self.assertEqual(order.currency, 'USD')
        self.assertFalse(order.is_paid)
        self.assertEqual(coupon.usage_count, 0)
        stripe_session.assert_called_once()
        checkout_line = stripe_session.call_args.kwargs['line_items'][0]
        self.assertEqual(checkout_line['price_data']['currency'], 'usd')
        self.assertEqual(checkout_line['price_data']['unit_amount'], 4000)

    def _make_stripe_order(self, session_id):
        from payments.models import StripePayment
        order = Order.objects.create(
            product=self.product, buyer=self.buyer, buyer_email='buyer@example.com',
            buyer_name='Buyer', amount_paid=Decimal('50.00'), currency='USD',
            is_paid=False, stripe_session_id=session_id,
        )
        StripePayment.objects.create(
            order=order, reference=f'ref-{session_id}', checkout_session_id=session_id,
            currency='USD', gross_amount=Decimal('50.00'),
            commission_percent_snapshot=Decimal('5'),
            platform_commission=Decimal('2.50'), seller_amount=Decimal('47.50'),
        )
        return order

    @override_settings(STRIPE_SECRET_KEY='sk_test_configured')
    def test_stripe_checkout_redirects_to_provider_payment_page(self):
        self.client.force_login(self.buyer)
        with patch('payments.views.stripe.checkout.Session.create') as stripe_session:
            stripe_session.return_value.id = 'cs_test_redirect'
            stripe_session.return_value.url = 'https://checkout.test/start'
            response = self.client.post(reverse('checkout', args=[self.product.pk]), {
                'buyer_name': 'Buyer', 'buyer_email': 'buyer@example.com',
            })
        self.assertEqual(response.status_code, 303, response.url)
        self.assertEqual(response.url, 'https://checkout.test/start')
        order = Order.objects.get()
        self.assertFalse(order.is_paid)
        success_url = stripe_session.call_args.kwargs['success_url']
        self.assertIn(reverse('payment_success'), success_url)
        self.assertIn('{CHECKOUT_SESSION_ID}', success_url)
        self.assertNotIn('/order/', success_url)

    @override_settings(STRIPE_SECRET_KEY='sk_test_configured')
    def test_stripe_return_without_paid_session_does_not_confirm_order(self):
        from types import SimpleNamespace
        order = self._make_stripe_order('cs_test_unpaid')
        session = SimpleNamespace(id='cs_test_unpaid', payment_status='unpaid', amount_total=5000, currency='usd', payment_intent=None)
        with patch('payments.views.stripe.checkout.Session.retrieve', return_value=session):
            response = self.client.get(reverse('payment_success'), {'session_id': 'cs_test_unpaid'})
        order.refresh_from_db()
        self.assertFalse(order.is_paid)
        self.assertRedirects(response, reverse('buyer_order_detail', args=[order.download_token]), fetch_redirect_response=False)

    @override_settings(STRIPE_SECRET_KEY='sk_test_configured')
    def test_stripe_return_with_paid_session_confirms_order(self):
        from types import SimpleNamespace
        order = self._make_stripe_order('cs_test_paid')
        session = SimpleNamespace(id='cs_test_paid', payment_status='paid', amount_total=5000, currency='usd', payment_intent='pi_test_paid')
        with patch('payments.views.stripe.checkout.Session.retrieve', return_value=session):
            response = self.client.get(reverse('payment_success'), {'session_id': 'cs_test_paid'})
        order.refresh_from_db()
        self.assertTrue(order.is_paid)
        self.assertRedirects(response, reverse('buyer_order_detail', args=[order.download_token]), fetch_redirect_response=False)

    def test_payment_success_without_session_does_not_show_confirmation(self):
        response = self.client.get(reverse('payment_success'))
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)
        self.assertNotEqual(response.status_code, 200)

    def test_unpaid_order_detail_shows_payment_pending_not_completed(self):
        order = Order.objects.create(
            product=self.product, buyer=self.buyer, buyer_email='buyer@example.com',
            buyer_name='Buyer', amount_paid=Decimal('50.00'), currency='USD', is_paid=False,
        )
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('buyer_order_detail', args=[order.download_token]))
        self.assertContains(response, 'Payment Pending')
        self.assertNotContains(response, 'Payment Completed')
        self.assertNotContains(response, 'Download File Now')
        self.assertNotContains(response, 'View Official Invoice')
        self.assertNotContains(response, 'Submit Review')

    def test_purchase_success_page_does_not_show_for_unpaid_order(self):
        order = self._make_stripe_order('cs_test_pending')
        response = self.client.get(reverse('purchase_success'), {'session_id': 'cs_test_pending'})
        self.assertRedirects(response, reverse('buyer_order_detail', args=[order.download_token]), fetch_redirect_response=False)
        response = self.client.get(reverse('purchase_success'))
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)

    @override_settings(USD_TO_NGN_RATE='')
    def test_coupon_validation_does_not_require_exchange_rate_for_product_currency(self):
        self.enable_pro_plan()
        Coupon.objects.create(profile=self.profile, code='SAVE', discount_type='fixed', discount_value=7)

        response = self.client.post(
            reverse('coupon_validate', args=[self.product.pk]),
            {'coupon_code': 'SAVE'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['valid'])
        self.assertEqual(response.json()['currency'], 'USD')
        self.assertEqual(response.json()['total'], '43.00')

    def test_hidden_store_products_cannot_be_viewed_or_checked_out(self):
        self.profile.store_visible = False
        self.profile.save(update_fields=['store_visible'])
        self.assertEqual(self.client.get(reverse('product_detail', args=[self.product.pk])).status_code, 404)
        self.client.force_login(self.buyer)
        self.assertEqual(
            self.client.get(reverse('start_conversation'), {'seller': self.profile.username_slug}).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse('checkout', args=[self.product.pk]), {
                'buyer_name': 'Buyer',
                'buyer_email': 'buyer@example.com',
            }).status_code,
            404,
        )
        self.assertEqual(Order.objects.count(), 0)

    def test_paystack_split_shares_and_minor_units(self):
        from payments.views import calculate_marketplace_shares, _minor_units
        commission, seller_share = calculate_marketplace_shares(Decimal('10000.00'), Decimal('5.00'))
        self.assertEqual(commission, Decimal('500.00'))
        self.assertEqual(seller_share, Decimal('9500.00'))
        self.assertEqual(_minor_units(Decimal('10000.00'), 'NGN'), 1000000)

    @patch('payments.views._paystack_request')
    @override_settings(PAYSTACK_SECRET_KEY='sk_test', SITE_URL='https://shop.example', USD_TO_NGN_RATE='1')
    def test_paystack_product_checkout_requires_verified_seller_account(self, paystack_request):
        from payments.models import SellerPayoutAccount
        self.enable_pro_plan()
        self.profile.store_currency = 'NGN'
        self.profile.save(update_fields=['store_currency'])
        self.product.currency = 'NGN'
        self.product.save(update_fields=['currency'])
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('checkout', args=[self.product.pk]), {
            'buyer_name': 'Buyer', 'buyer_email': 'buyer@example.com',
        })
        self.assertRedirects(response, reverse('product_detail', args=[self.product.pk]))
        self.assertEqual(Order.objects.count(), 0)
        paystack_request.assert_not_called()
        payout = SellerPayoutAccount.objects.create(
            seller=self.profile,
            business_name='Test Owner Store',
            country_code='NG',
            currency='NGN',
            bank_code='044',
            account_number_last4='1234',
            account_name='Test',
            subaccount_code='ACCT_test',
            subaccount_status='active',
            provider_status='active',
            is_active=True,
            is_verified=True,
            onboarding_status='active',
            status='verified',
        )
        paystack_request.return_value = {'authorization_url': 'https://checkout.paystack.test/start'}
        response = self.client.post(reverse('checkout', args=[self.product.pk]), {
            'buyer_name': 'Buyer', 'buyer_email': 'buyer@example.com',
        })
        self.assertEqual(response.status_code, 303)
        payload = paystack_request.call_args.kwargs['payload']
        self.assertEqual(payload['subaccount'], payout.subaccount_code)
        self.assertEqual(payload['transaction_charge'], 100)
        order = Order.objects.get()
        self.assertFalse(order.is_paid)

    def test_product_upload_is_rejected_when_it_exceeds_plan_storage(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.owner)
        SubscriptionPlan.objects.filter(slug='free').update(storage_limit_mb=1)
        upload = SimpleUploadedFile('large.bin', b'x' * (1024 * 1024 + 1))
        response = self.client.post(reverse('add_product'), {
            'title': 'Too large',
            'description': 'Storage limit test',
            'category': 'other',
            'product_type': 'digital',
            'price': '1.00',
            'shipping_fee': '0.00',
            'inventory_count': '1',
            'file': upload,
        }, follow=True)

        self.assertContains(response, 'exceed your plan storage limit')
        self.assertFalse(Product.objects.filter(title='Too large').exists())

    def test_paystack_verification_requires_matching_reference_amount_and_currency(self):
        from payments.models import PaystackPayment
        from payments.views import _confirm_paystack_product_payment
        self.profile.store_currency = 'NGN'
        self.profile.save(update_fields=['store_currency'])
        order = Order.objects.create(product=self.product, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=Decimal('50.00'))
        payment = PaystackPayment.objects.create(order=order, reference='ref-pending', currency='NGN', gross_amount=50, platform_commission=2.5, seller_amount=47.5)
        self.assertIsNone(_confirm_paystack_product_payment(payment.reference, {'status': 'success', 'reference': 'ref-pending', 'amount': 4999, 'currency': 'NGN'}))
        self.assertIsNone(_confirm_paystack_product_payment(payment.reference, {'status': 'success', 'reference': 'wrong', 'amount': 5000, 'currency': 'NGN'}))
        self.assertIsNone(_confirm_paystack_product_payment(payment.reference, {'status': 'success', 'reference': 'ref-pending', 'amount': 5000, 'currency': 'USD'}))
        order.refresh_from_db()
        self.assertFalse(order.is_paid)

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_ai_context_and_faqs_are_seller_scoped_and_ai_can_be_disabled(self):
        from chat.models import AssistantConfiguration, StoreFAQ, Conversation
        from chat.ai_assistant import generate_ai_reply
        from unittest.mock import patch
        config = AssistantConfiguration.objects.create(seller=self.profile)
        self.save_test_gemini_key(config)
        faq = StoreFAQ.objects.create(seller=self.profile, question='Refund policy?', answer='Contact seller for refund review.')
        stranger = User.objects.create_user(username='other-store-owner', password='test-password')
        StoreFAQ.objects.create(seller=stranger.profile, question='Secret?', answer='private seller answer')
        conversation = Conversation.objects.create(seller=self.profile, buyer_name='Buyer', buyer_email='buyer@example.com')
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini_call:
            gemini_call.return_value.__enter__.return_value.read.return_value = b'{"candidates":[{"content":{"parts":[{"text":"Unknown answer"}]}}]}'
            answer = generate_ai_reply(conversation, 'What is the refund?')
        sent_prompt = gemini_call.call_args.args[0].data.decode()
        self.assertIn(faq.answer, sent_prompt)
        self.assertNotIn('private seller answer', sent_prompt)
        self.assertNotIn('other-store-owner', sent_prompt)
        self.assertTrue(answer)
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini_call:
            self.assertIn('enough information', generate_ai_reply(conversation, 'xyzzy'))
        gemini_call.assert_not_called()
        faq.delete()
        config.enabled = False
        config.save()
        self.assertIn('unavailable', generate_ai_reply(conversation, 'question').lower())

    def test_custom_knowledge_sources_are_retrieved_only_for_their_seller(self):
        from chat.ai_assistant import _knowledge_documents
        from chat.models import StoreKnowledgeSource
        StoreKnowledgeSource.objects.create(
            seller=self.profile,
            title='Shipping',
            content='Orders ship every Friday.',
        )
        other = User.objects.create_user(username='knowledge-owner', password='test-password')
        StoreKnowledgeSource.objects.create(
            seller=other.profile,
            title='Private shipping',
            content='Confidential shipping information.',
        )
        texts = [document['text'] for document in _knowledge_documents(self.profile)[0]]
        self.assertTrue(any('Orders ship every Friday.' in text for text in texts))
        self.assertFalse(any('Confidential shipping information.' in text for text in texts))

    def test_ai_answers_only_from_the_configured_store_context(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, Conversation, StoreKnowledgeSource
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        StoreKnowledgeSource.objects.create(
            seller=self.profile,
            title='Delivery information',
            content='This store delivers orders in three business days.',
        )
        other = User.objects.create_user(username='other-context-owner', password='test-password')
        StoreKnowledgeSource.objects.create(
            seller=other.profile,
            title='Private delivery',
            content='Other seller delivers confidential orders in one hour.',
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        with patch(
            'chat.ai_assistant._call_gemini',
            return_value={'candidates': [{'content': {'parts': [{'text': 'Three business days.'}]}}]},
        ) as gemini:
            answer, _unanswered, recommendations = generate_ai_reply_with_recommendations(
                conversation,
                'How long does delivery take?',
            )
        payload = gemini.call_args.args[2]
        system_instruction = payload['system_instruction']['parts'][0]['text']
        request_context = payload['contents'][0]['parts'][0]['text']
        self.assertEqual(answer, 'Three business days.')
        self.assertEqual(recommendations, [])
        self.assertIn('dedicated exclusively', system_instruction)
        self.assertIn('Base store-specific facts', system_instruction)
        self.assertIn('without making unsupported claims about this store', system_instruction)
        self.assertIn('This store delivers orders in three business days.', request_context)
        self.assertNotIn('confidential orders in one hour', request_context)

    def test_order_chat_context_uses_secure_download_route_for_paid_digital_order(self):
        from chat.ai_assistant import _order_document
        from chat.models import Conversation
        from django.test import override_settings

        self.product.file = 'products/course.pdf'
        self.product.save(update_fields=['file'])
        order = Order.objects.create(
            product=self.product,
            buyer=self.buyer,
            buyer_email=self.buyer.email,
            buyer_name=self.buyer.username,
            amount_paid=Decimal('50.00'),
            is_paid=True,
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name=self.buyer.username,
            buyer_email=self.buyer.email,
            order=order,
        )

        with override_settings(SITE_URL='https://store.example.com'):
            document = _order_document(conversation)

        self.assertIn(
            f'https://store.example.com{reverse("download", args=[order.download_token])}',
            document['text'],
        )

    def test_product_reference_is_prioritized_in_ai_context_and_rendered_in_chat(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, StoreQuestionAnswer, question_key_for
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        StoreQuestionAnswer.objects.create(
            seller=self.profile,
            question_key=question_key_for('What is included in this?'),
            question='What is included in this?',
            answer='Generic saved answer.',
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        with patch(
            'chat.ai_assistant._call_gemini',
            return_value={'candidates': [{'content': {'parts': [{'text': 'Here are the course details.'}]}}]},
        ) as gemini:
            self.client.force_login(self.buyer)
            response = self.client.post(
                reverse('buyer_send_message', args=[conversation.buyer_token]),
                {
                    'content': 'What is included in this?',
                    'product_reference': self.product.pk,
                },
            )

        self.assertEqual(response.status_code, 302)
        buyer_message = conversation.messages.get(sender_type='buyer')
        ai_message = conversation.messages.get(sender_type='ai')
        self.assertEqual(buyer_message.product_reference, self.product)
        self.assertEqual(ai_message.product_reference, self.product)
        request_context = gemini.call_args.args[2]['contents'][0]['parts'][0]['text']
        self.assertIn('Product: Course.', request_context)
        self.assertIn(reverse('product_detail', args=[self.product.pk]), request_context)
        self.assertNotEqual(ai_message.content, 'Generic saved answer.')

        buyer_chat = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertContains(buyer_chat, f'href="{reverse("product_detail", args=[self.product.pk])}"')
        self.client.force_login(self.owner)
        seller_chat = self.client.get(reverse('seller_chat', args=[conversation.pk]))
        self.assertContains(seller_chat, 'Product reference')
        self.assertContains(seller_chat, f'href="{reverse("product_detail", args=[self.product.pk])}"')

        stranger = User.objects.create_user(username='chat-reference-stranger', password='test-password')
        other_product = Product.objects.create(
            profile=stranger.profile,
            title='Private product',
            description='Not this store product',
        )
        before_count = conversation.messages.count()
        self.client.post(
            reverse('seller_chat', args=[conversation.pk]),
            {'content': 'A reply', 'product_reference': other_product.pk},
        )
        self.assertEqual(conversation.messages.count(), before_count)

    def test_seller_can_ask_store_ai_privately_about_selected_product(self):
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        self.client.force_login(self.owner)

        with patch(
            'chat.views.generate_ai_reply_with_recommendations',
            return_value=('The course includes lifetime access.', False, []),
        ) as ask_ai:
            response = self.client.post(
                reverse('seller_chat', args=[conversation.pk]),
                {
                    'action': 'ask_store_ai',
                    'content': 'What is included?',
                    'product_reference': self.product.pk,
                },
            )

        self.assertRedirects(response, reverse('seller_chat', args=[conversation.pk]), fetch_redirect_response=False)
        ask_ai.assert_called_once_with(
            conversation,
            'What is included?',
            referenced_product=self.product,
            raise_on_gemini_error=True,
        )
        self.assertEqual(conversation.messages.count(), 0)
        seller_chat = self.client.get(reverse('seller_chat', args=[conversation.pk]))
        self.assertContains(seller_chat, 'Private AI answer: The course includes lifetime access.')
        self.client.force_login(self.buyer)
        buyer_chat = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertNotContains(buyer_chat, 'The course includes lifetime access.')

    def test_product_chat_start_redirects_to_namespaced_route_target(self):
        self.buyer.profile.account_type = 'buyer'
        self.buyer.profile.save(update_fields=['account_type'])
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('start_conversation'), {'product': self.product.pk})

        conversation = Conversation.objects.get(
            seller=self.profile,
            buyer_email=self.buyer.email,
            product=self.product,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertEqual(self.client.get(response.url).status_code, 200)

    def test_logged_in_product_chat_skips_contact_form_and_references_product(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation

        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.buyer.profile.account_type = 'buyer'
        self.buyer.profile.display_name = 'Buyer Display Name'
        self.buyer.profile.save(update_fields=['account_type', 'display_name'])
        self.client.force_login(self.buyer)

        response = self.client.get(
            reverse('start_conversation'),
            {'product': self.product.pk},
        )

        conversation = Conversation.objects.get(
            seller=self.profile,
            buyer_email=self.buyer.email,
            product=self.product,
        )
        self.assertEqual(conversation.buyer_name, 'Buyer Display Name')
        self.assertEqual(conversation.buyer_email, self.buyer.email)
        self.assertRedirects(
            response,
            reverse('buyer_chat', args=[conversation.buyer_token]),
            fetch_redirect_response=False,
        )
        welcome = conversation.messages.get(sender_type='ai')
        self.assertEqual(welcome.product_reference, self.product)

        chat_page = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertEqual(chat_page.status_code, 200)
        self.assertNotContains(chat_page, 'Your Full Name')
        self.assertNotContains(chat_page, 'Your Email Address')
        self.assertContains(chat_page, f'href="{reverse("product_detail", args=[self.product.pk])}"')
        self.assertContains(chat_page, 'Course')

    def test_anonymous_product_chat_requires_login_then_opens_chat(self):
        from urllib.parse import parse_qs, urlparse
        from chat.models import Conversation

        response = self.client.get(
            reverse('start_conversation'),
            {'product': self.product.pk},
        )

        self.assertEqual(response.status_code, 302)
        login_url = urlparse(response.url)
        self.assertEqual(login_url.path, reverse('login'))
        next_url = parse_qs(login_url.query)['next'][0]
        self.assertEqual(
            next_url,
            f"{reverse('start_conversation')}?product={self.product.pk}",
        )
        self.assertFalse(Conversation.objects.exists())

        login_response = self.client.post(
            response.url,
            {'username': self.buyer.username, 'password': 'test-password'},
        )
        self.assertRedirects(
            login_response,
            next_url,
            fetch_redirect_response=False,
        )
        chat_start_response = self.client.get(login_response.url)
        conversation = Conversation.objects.get(
            seller=self.profile,
            buyer_email=self.buyer.email,
            product=self.product,
        )
        self.assertRedirects(
            chat_start_response,
            reverse('buyer_chat', args=[conversation.buyer_token]),
            fetch_redirect_response=False,
        )

    def test_buyer_chat_requires_login_and_is_scoped_to_account_email(self):
        from urllib.parse import parse_qs, urlparse
        from chat.models import Conversation

        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email=self.buyer.email,
        )
        chat_url = reverse('buyer_chat', args=[conversation.buyer_token])
        response = self.client.get(chat_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response.url).path, reverse('login'))
        self.assertEqual(parse_qs(urlparse(response.url).query)['next'][0], chat_url)

        other_buyer = User.objects.create_user(
            username='different-chat-buyer',
            email='different@example.com',
            password='test-password',
        )
        self.client.force_login(other_buyer)
        self.assertEqual(self.client.get(chat_url).status_code, 404)

        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(chat_url).status_code, 200)

    def test_product_chat_messages_and_ai_replies_inherit_product_reference(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation

        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name=self.buyer.get_username(),
            buyer_email=self.buyer.email,
            product=self.product,
            ai_enabled=True,
        )
        self.client.force_login(self.buyer)
        with patch(
            'chat.views.generate_ai_reply_with_recommendations',
            return_value=('The course contains these lessons.', False, []),
        ) as ask_ai:
            response = self.client.post(
                reverse('buyer_send_message', args=[conversation.buyer_token]),
                {'content': 'What does the course include?'},
            )

        self.assertEqual(response.status_code, 302)
        buyer_message = conversation.messages.get(sender_type='buyer')
        ai_message = conversation.messages.get(sender_type='ai')
        self.assertEqual(buyer_message.product_reference, self.product)
        self.assertEqual(ai_message.product_reference, self.product)
        ask_ai.assert_called_once_with(
            conversation,
            'What does the course include?',
            referenced_product=self.product,
        )

    def test_seller_cannot_ask_store_ai_about_foreign_product(self):
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        stranger = User.objects.create_user(username='private-reference-owner', password='test-password')
        foreign_product = Product.objects.create(
            profile=stranger.profile,
            title='Private product',
            description='Not this store product',
        )
        self.client.force_login(self.owner)

        with patch('chat.views.generate_ai_reply_with_recommendations') as ask_ai:
            response = self.client.post(
                reverse('seller_chat', args=[conversation.pk]),
                {
                    'action': 'ask_store_ai',
                    'content': 'What is included?',
                    'product_reference': foreign_product.pk,
                },
            )

        self.assertRedirects(response, reverse('seller_chat', args=[conversation.pk]), fetch_redirect_response=False)
        ask_ai.assert_not_called()
        self.assertEqual(conversation.messages.count(), 0)
        seller_chat = self.client.get(reverse('seller_chat', args=[conversation.pk]))
        self.assertContains(seller_chat, 'Enter a message and choose a product from this store')

    def test_ai_rejects_referenced_products_from_another_store(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        stranger = User.objects.create_user(username='foreign-reference-owner', password='test-password')
        foreign_product = Product.objects.create(
            profile=stranger.profile,
            title='Private product',
            description='Private product details',
        )

        with self.assertRaisesMessage(ValueError, 'must be active and belong to this visible store'):
            generate_ai_reply_with_recommendations(
                conversation,
                'Tell me about this product.',
                referenced_product=foreign_product,
            )

    def test_ai_recommends_an_available_related_product_from_only_that_store(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, ChatMessage, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        Product.objects.create(
            profile=self.profile,
            title='Blue Hoodie',
            description='A blue cotton hoodie.',
            product_type='physical',
            category='clothing',
            inventory_count=0,
            price=25,
        )
        recommendation = Product.objects.create(
            profile=self.profile,
            title='Red Hoodie',
            description='A red cotton hoodie.',
            product_type='physical',
            category='clothing',
            inventory_count=2,
            price=30,
            thumbnail='thumbnails/red-hoodie.jpg',
        )
        other = User.objects.create_user(username='other-product-owner', password='test-password')
        Product.objects.create(
            profile=other.profile,
            title='Blue Hoodie',
            description='Another blue hoodie.',
            product_type='physical',
            inventory_count=10,
            price=10,
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        with patch('chat.ai_assistant._call_gemini') as gemini:
            answer, unanswered, recommended = generate_ai_reply_with_recommendations(
                conversation,
                'Do you have Blue Hoodie available?',
            )
        self.assertIn('currently do not have Blue Hoodie', answer)
        self.assertIn('Would you like to see them?', answer)
        self.assertFalse(unanswered)
        self.assertEqual(recommended, [recommendation])
        gemini.assert_not_called()
        self.client.force_login(self.buyer)

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'Do you have Blue Hoodie available?'},
        )
        self.assertEqual(response.status_code, 302)
        pending_message = ChatMessage.objects.get(
            conversation=conversation,
            sender_type='ai',
            recommendations_pending=True,
        )
        self.assertEqual(
            list(pending_message.recommended_products.all()),
            [recommendation],
        )
        self.assertNotContains(self.client.get(reverse('buyer_chat', args=[conversation.buyer_token])), 'red-hoodie.jpg')

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'Yes, please'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        shown_message = ChatMessage.objects.get(
            conversation=conversation,
            content__startswith='Absolutely!',
        )
        self.assertEqual(list(shown_message.recommended_products.all()), [recommendation])
        page = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'red-hoodie.jpg')
        self.assertContains(page, 'See more products in this store')
        self.assertContains(page, reverse('public_profile', args=[self.profile.username_slug]))

    def test_shoes_availability_returns_matching_products_from_the_store(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        shoes = [
            Product.objects.create(
                profile=self.profile,
                title=f'Shoe option {number}',
                description='Comfortable everyday footwear.',
                product_type='physical',
                category='footwear',
                inventory_count=5,
            )
            for number in range(4)
        ]
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        answer, unanswered, recommendations = generate_ai_reply_with_recommendations(
            conversation,
            'Is there shoes available in your store?',
        )
        self.assertIn('currently have shoes & footwear available', answer)
        self.assertIn('Here are a few options you might like.', answer)
        self.assertFalse(unanswered)
        self.assertEqual(len(recommendations), 3)
        self.assertTrue(set(recommendations).issubset(set(shoes)))

    def test_unavailable_item_with_no_available_store_products_has_no_recommendations(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.product.is_active = False
        self.product.save(update_fields=['is_active'])
        Product.objects.create(
            profile=self.profile,
            title='Blue Shoes',
            description='Leather footwear.',
            product_type='physical',
            category='footwear',
            inventory_count=0,
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        answer, unanswered, recommendations = generate_ai_reply_with_recommendations(
            conversation,
            'Do you have Blue Shoes?',
        )
        self.assertIn("don't have any products available", answer)
        self.assertFalse(unanswered)
        self.assertEqual(recommendations, [])

    def test_ai_answers_price_and_more_followups_from_products_shown_in_chat(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        second = Product.objects.create(
            profile=self.profile,
            title='Second Jacket',
            description='A warm winter jacket.',
            product_type='physical',
            category='clothing',
            inventory_count=2,
            price=20,
        )
        first = Product.objects.create(
            profile=self.profile,
            title='First Jacket',
            description='A light waterproof jacket.',
            product_type='physical',
            category='clothing',
            inventory_count=3,
            price=Decimal('12.00'),
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        displayed_recommendations = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name='Store Assistant',
            content='Here are a few options.',
        )
        displayed_recommendations.recommended_products.set([first, second])
        self.client.force_login(self.buyer)

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'How much is the first one?'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        price_reply = ChatMessage.objects.filter(
            conversation=conversation,
            sender_type='ai',
        ).latest('created_at')
        self.assertEqual(
            price_reply.content,
            f'First Jacket costs {str(first.price)} {first.currency}.',
        )
        self.assertEqual(price_reply.recommended_products.count(), 0)

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'Can I see more products?'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        more_reply = ChatMessage.objects.filter(
            conversation=conversation,
            sender_type='ai',
        ).latest('created_at')
        self.assertIn('browse all available products', more_reply.content)
        self.assertEqual(set(more_reply.recommended_products.all()), {first, second})
        page = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertContains(page, reverse('public_profile', args=[self.profile.username_slug]))

    def test_initial_chat_recommendations_are_attached_to_the_actual_ai_reply(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        product = Product.objects.create(
            profile=self.profile,
            title='Everyday Shoes',
            description='Comfortable footwear.',
            product_type='physical',
            category='footwear',
            inventory_count=4,
            thumbnail='thumbnails/everyday-shoes.jpg',
        )
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('start_conversation'), {
            'seller': self.profile.username_slug,
            'buyer_name': 'Buyer',
            'buyer_email': 'buyer@example.com',
            'subject': 'Product question',
            'initial_message': 'Do you have shoes?',
        })
        self.assertEqual(response.status_code, 302)
        conversation = Conversation.objects.get(seller=self.profile)
        ai_messages = list(conversation.messages.filter(sender_type='ai').order_by('created_at'))
        self.assertEqual(ai_messages[0].recommended_products.count(), 0)
        self.assertEqual(list(ai_messages[-1].recommended_products.all()), [product])
        self.assertFalse(ai_messages[-1].recommendations_pending)

    def test_declining_recommendations_hides_products_and_replies_politely(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        product = Product.objects.create(
            profile=self.profile,
            title='Blue Wallet',
            description='A leather wallet.',
            product_type='physical',
            category='accessories',
            inventory_count=2,
            thumbnail='thumbnails/blue-wallet.jpg',
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        pending = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name='Store Assistant',
            content='Would you like to see it?',
            recommendations_pending=True,
        )
        pending.recommended_products.add(product)
        self.client.force_login(self.buyer)

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'No, thanks'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(pending.recommended_products.count(), 0)
        reply = ChatMessage.objects.filter(
            conversation=conversation,
            sender_type='ai',
        ).latest('created_at')
        self.assertIn('No problem!', reply.content)
        page = self.client.get(reverse('buyer_chat', args=[conversation.buyer_token]))
        self.assertNotContains(page, 'blue-wallet.jpg')

    def test_no_same_category_offers_other_store_items_on_yes(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, ChatMessage, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        Product.objects.create(
            profile=self.profile,
            title='Blue Shoes',
            description='Leather footwear.',
            product_type='physical',
            category='footwear',
            inventory_count=0,
        )
        alternative = Product.objects.create(
            profile=self.profile,
            title='Leather Wallet',
            description='A hand-stitched wallet.',
            product_type='physical',
            category='accessories',
            inventory_count=4,
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        answer, _unanswered, recommendations = generate_ai_reply_with_recommendations(
            conversation,
            'Is there shoes available in your store?',
        )
        self.assertEqual(
            answer,
            'Sorry, we do not have shoes in our store, but we have other items available. Would you like to see them?',
        )
        self.assertIn(alternative, recommendations)
        self.assertLessEqual(len(recommendations), 3)

        pending = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name='Store Assistant',
            content=answer,
            recommendations_pending=True,
        )
        pending.recommended_products.set(recommendations)
        self.client.force_login(self.buyer)
        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'Yes'},
        )
        self.assertEqual(response.status_code, 302)
        shown = ChatMessage.objects.get(conversation=conversation, content__startswith='Absolutely!')
        self.assertIn(alternative, list(shown.recommended_products.all()))

    def test_ai_reports_no_related_available_product_without_leaking_other_stores(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        from chat.models import AssistantConfiguration, Conversation
        AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        Product.objects.create(
            profile=self.profile,
            title='Blue Hoodie',
            description='A blue cotton hoodie.',
            product_type='physical',
            inventory_count=0,
        )
        other = User.objects.create_user(username='unrelated-other-product-owner', password='test-password')
        Product.objects.create(
            profile=other.profile,
            title='Blue Telescope',
            description='A telescope from another seller.',
            product_type='physical',
            inventory_count=5,
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        answer, unanswered, recommendations = generate_ai_reply_with_recommendations(
            conversation,
            'Is the Blue Hoodie available?',
        )
        self.assertIn('but we have other items', answer)
        self.assertFalse(unanswered)
        self.assertIn(self.product, recommendations)
        self.assertTrue(all(product.profile_id == self.profile.pk for product in recommendations))

    def test_course_product_requires_downloadable_materials_and_uses_digital_fulfillment(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from products.forms import ProductForm
        form_data = {
            'title': 'Intro to Design',
            'description': 'A self-paced design course.',
            'category': 'courses_tutorials',
            'product_type': 'course',
            'price': '25.00',
            'shipping_fee': '0.00',
            'is_active': 'on',
        }
        missing_file_form = ProductForm(form_data)
        self.assertFalse(missing_file_form.is_valid())
        self.assertIn('file', missing_file_form.errors)

        form = ProductForm(
            form_data,
            files={'file': SimpleUploadedFile('course.pdf', b'course materials', content_type='application/pdf')},
        )
        self.assertTrue(form.is_valid(), form.errors)
        course = form.save(commit=False)
        course.profile = self.profile
        course.file = 'products/course.pdf'
        course.save()
        self.profile.store_visible = True
        self.profile.save(update_fields=['store_visible'])
        self.assertTrue(course.is_course())
        self.assertFalse(course.is_physical())
        self.assertTrue(course.is_in_stock())
        self.assertContains(self.client.get(reverse('product_detail', args=[course.pk])), 'Online Course')
        order = Order.objects.create(
            product=course,
            buyer=self.buyer,
            buyer_email='buyer@example.com',
            buyer_name='Buyer',
            amount_paid=Decimal('25.00'),
            is_paid=True,
        )
        self.client.force_login(self.buyer)
        order_page = self.client.get(reverse('buyer_order_detail', args=[order.download_token]))
        self.assertContains(order_page, 'Your Course Materials Are Ready')
        self.assertContains(order_page, 'Download Course Materials')
        self.assertNotContains(order_page, 'Delivery Address')

    def test_saved_question_answer_overrides_ai_for_normalized_exact_question(self):
        from chat.ai_assistant import generate_ai_reply_result
        from chat.models import AssistantConfiguration, Conversation, StoreQuestionAnswer, question_key_for
        config = AssistantConfiguration.objects.create(seller=self.profile)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        question = '  What   is your return policy? '
        saved = StoreQuestionAnswer.objects.create(
            seller=self.profile,
            question_key=question_key_for('What is your return policy?'),
            question='What is your return policy?',
            answer='Returns are accepted within 14 days.',
            answer_source='manual',
        )
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini:
            answer, unanswered = generate_ai_reply_result(conversation, question)
        self.assertEqual(answer, saved.answer)
        self.assertFalse(unanswered)
        gemini.assert_not_called()
        config.enabled = False
        config.save(update_fields=['enabled'])
        self.assertIn('unavailable', generate_ai_reply_result(conversation, question)[0])

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_buyer_start_and_followup_chat_receive_persisted_gemini_replies(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, StoreFAQ
        self.profile.store_policies = 'Shipping is available nationwide.'
        self.profile.save(update_fields=['store_policies'])
        config = AssistantConfiguration.objects.create(
            seller=self.profile,
            enabled=True,
            assistant_name='Switnexx Assistant',
            welcome_message='Welcome to the store.',
        )
        self.save_test_gemini_key(config, 'buyer-chat-test-key')
        StoreFAQ.objects.create(
            seller=self.profile,
            question='What is your shipping time?',
            answer='Orders ship within three business days.',
        )

        first_call = self.fake_gemini_reply('Orders ship within three business days.')
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('start_conversation'), {
            'seller': self.profile.username_slug,
            'buyer_name': 'Buyer',
            'buyer_email': 'buyer@example.com',
            'subject': 'Shipping question',
            'initial_message': 'What is your shipping time?',
        })
        self.assertEqual(response.status_code, 302)
        conversation = Conversation.objects.get(seller=self.profile)
        messages = list(conversation.messages.order_by('created_at'))
        self.assertEqual(
            [message.sender_type for message in messages],
            ['buyer', 'ai', 'ai'],
        )
        self.assertEqual(messages[1].content, 'Welcome to the store.')
        self.assertEqual(messages[2].content, 'Orders ship within three business days.')
        self.assertFalse(messages[0].is_unanswered)
        request = first_call.call_args.args[0]
        self.assertEqual(request.get_header('X-goog-api-key'), 'buyer-chat-test-key')
        self.assertNotIn('buyer-chat-test-key', request.full_url)

        chat_page = self.client.get(response.url)
        self.assertEqual(chat_page.status_code, 200)
        self.assertContains(chat_page, 'Orders ship within three business days.')
        self.assertContains(chat_page, 'Ask AI')
        self.assertContains(chat_page, 'id="buyer-message-form"')
        self.assertContains(chat_page, 'data-auto-reply="true"')

        self.fake_gemini_reply('The shipping reply for your follow-up.')
        send_response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'How long for shipping?'},
        )
        self.assertRedirects(
            send_response,
            reverse('buyer_chat', args=[conversation.buyer_token]),
            fetch_redirect_response=False,
        )
        conversation.refresh_from_db()
        buyer_message = conversation.messages.filter(sender_type='buyer').latest('created_at')
        ai_message = conversation.messages.filter(sender_type='ai').latest('created_at')
        self.assertFalse(buyer_message.is_unanswered)
        self.assertEqual(ai_message.content, 'The shipping reply for your follow-up.')

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_buyer_ask_ai_works_when_auto_reply_is_paused(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, StoreFAQ
        config = AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.save_test_gemini_key(config)
        StoreFAQ.objects.create(
            seller=self.profile,
            question='What is your delivery time?',
            answer='Delivery takes three days.',
        )
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
            ai_enabled=False,
        )
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('buyer_chat', args=[conversation.buyer_token])).status_code, 200)
        gemini = self.fake_gemini_reply('Delivery takes three days.')

        response = self.client.post(
            reverse('buyer_send_message', args=[conversation.buyer_token]),
            {'content': 'How long does shipping take?', 'ask_ai': '1'},
        )
        self.assertRedirects(
            response,
            reverse('buyer_chat', args=[conversation.buyer_token]),
            fetch_redirect_response=False,
        )
        conversation.refresh_from_db()
        self.assertFalse(conversation.ai_enabled)
        self.assertEqual(
            conversation.messages.filter(sender_type='ai').latest('created_at').content,
            'Delivery takes three days.',
        )
        self.assertEqual(gemini.call_count, 1)

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_assistant_settings_shows_store_key_state(self):
        self.client.force_login(self.owner)
        url = reverse('ai_assistant_settings')
        missing = self.client.get(url)
        self.assertEqual(missing.status_code, 200)
        self.assertContains(missing, 'Add your own Gemini API key')
        config = missing.context['config']
        self.save_test_gemini_key(config, 'seller-private-key')
        configured = self.client.get(url)
        self.assertContains(configured, 'A key is saved for this store')
        self.assertNotContains(configured, 'seller-private-key')
        self.assertNotContains(configured, config.gemini_api_key_encrypted)

        self.client.post(url, {
            'enabled': 'on',
            'assistant_name': config.assistant_name,
            'welcome_message': config.welcome_message,
            'tone': config.tone,
            'custom_instructions': config.custom_instructions,
            'gemini_api_key': '',
        })
        config.refresh_from_db()
        from chat.credentials import decrypt_gemini_api_key
        self.assertEqual(decrypt_gemini_api_key(config.gemini_api_key_encrypted), 'seller-private-key')

        self.client.post(url, {
            'enabled': 'on',
            'assistant_name': config.assistant_name,
            'welcome_message': config.welcome_message,
            'tone': config.tone,
            'custom_instructions': config.custom_instructions,
            'gemini_api_key': 'replacement-key',
        })
        config.refresh_from_db()
        self.assertNotEqual(config.gemini_api_key_encrypted, 'replacement-key')
        self.assertEqual(decrypt_gemini_api_key(config.gemini_api_key_encrypted), 'replacement-key')

        self.client.post(url, {
            'clear_gemini_api_key': 'on',
            'assistant_name': config.assistant_name,
            'welcome_message': config.welcome_message,
            'tone': config.tone,
            'custom_instructions': config.custom_instructions,
        })
        config.refresh_from_db()
        self.assertEqual(config.gemini_api_key_encrypted, '')

    @override_settings(GEMINI_ENCRYPTION_KEY='')
    def test_saving_gemini_key_requires_server_encryption_key(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse('ai_assistant_settings'), {
            'gemini_api_key': 'must-not-be-saved',
            'assistant_name': 'Store Assistant',
        }, follow=True)
        self.assertContains(response, 'GEMINI_ENCRYPTION_KEY is not configured')
        from chat.models import AssistantConfiguration
        self.assertFalse(AssistantConfiguration.objects.filter(
            seller=self.profile,
            gemini_api_key_encrypted='must-not-be-saved',
        ).exists())

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_ai_answer_generation_calls_gemini_when_lexical_retrieval_has_no_match(self):
        import json
        from chat.ai_assistant import generate_ai_reply_result
        from chat.models import AssistantConfiguration, Conversation
        config = AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.save_test_gemini_key(config)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        response_body = json.dumps({
            'candidates': [{'content': {'parts': [{'text': 'I can help with that. Please contact the store for current details.'}]}}],
        }).encode()
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini:
            gemini.return_value.__enter__.return_value.read.return_value = response_body
            answer, unanswered = generate_ai_reply_result(
                conversation,
                'Quizzical zymurgy flibbertigibbet?',
                allow_unmatched_documents=True,
            )
        self.assertIn('contact the store', answer)
        self.assertFalse(unanswered)
        gemini.assert_called_once()

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY, GEMINI_MODEL='gemini-test-model')
    def test_ai_uses_configured_gemini_model(self):
        import json
        from chat.ai_assistant import generate_ai_reply_result
        from chat.models import AssistantConfiguration, Conversation
        config = AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.save_test_gemini_key(config)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        response_body = json.dumps({
            'candidates': [{'content': {'parts': [{'text': 'A grounded answer.'}]}}],
        }).encode()
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini:
            gemini.return_value.__enter__.return_value.read.return_value = response_body
            answer, _unanswered = generate_ai_reply_result(
                conversation,
                'What is the return policy?',
                allow_unmatched_documents=True,
            )
        self.assertEqual(answer, 'A grounded answer.')
        request = gemini.call_args.args[0]
        self.assertEqual(request.full_url, 'https://generativelanguage.googleapis.com/v1beta/models/gemini-test-model:generateContent')
        self.assertEqual(request.get_header('X-goog-api-key'), 'test-key')
        self.assertEqual(gemini.call_args.kwargs['timeout'], 30)

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_ai_suggestion_surfaces_gemini_http_errors_without_secrets(self):
        import urllib.error
        from chat.ai_assistant import GeminiResponseError, generate_ai_reply_result
        from chat.models import AssistantConfiguration, Conversation
        config = AssistantConfiguration.objects.create(seller=self.profile, enabled=True)
        self.save_test_gemini_key(config, 'private')
        conversation = Conversation(seller=self.profile)
        provider_error = urllib.error.HTTPError(
            'https://generativelanguage.googleapis.com/generateContent?key=private',
            429,
            'Too Many Requests',
            {},
            None,
        )
        with patch('chat.ai_assistant.urllib.request.urlopen', side_effect=provider_error):
            with self.assertRaisesRegex(GeminiResponseError, 'HTTP 429') as raised:
                generate_ai_reply_result(
                    conversation,
                    'What is your policy?',
                    allow_unmatched_documents=True,
                    raise_on_gemini_error=True,
                )
        self.assertNotIn('private', str(raised.exception))

    def test_owner_can_save_manual_and_bulk_ai_answers_for_own_questions(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, StoreQuestionAnswer, question_key_for
        self.client.force_login(self.owner)
        AssistantConfiguration.objects.create(seller=self.profile, enabled=False)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        questions = ['How long is shipping?', 'Do you accept returns?']
        for question in questions:
            ChatMessage.objects.create(
                conversation=conversation,
                sender_type='buyer',
                sender_name='Buyer',
                content=question,
            )

        page = self.client.get(reverse('ai_assistant_settings'))
        self.assertContains(page, 'Question answers')
        self.assertContains(page, 'How long is shipping?')
        self.assertContains(page, 'bulk-question-answers')

        first_key = question_key_for(questions[0])
        response = self.client.post(reverse('ai_question_answers'), {
            'action': f'save:{first_key}',
            f'answer_{first_key}': 'Shipping takes 3 to 5 business days.',
        })
        self.assertRedirects(response, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        saved = StoreQuestionAnswer.objects.get(seller=self.profile, question_key=first_key)
        self.assertEqual(saved.answer, 'Shipping takes 3 to 5 business days.')
        self.assertEqual(saved.answer_source, 'manual')
        page = self.client.get(reverse('ai_assistant_settings'))
        first_row = next(
            row for row in page.context['question_rows']
            if row['key'] == first_key
        )
        self.assertEqual(first_row['answer_text'], saved.answer)
        self.assertContains(
            page,
            f'<textarea id="answer-{first_key}" name="answer_{first_key}"',
        )
        self.assertContains(page, saved.answer)

        second_key = question_key_for(questions[1])
        config = AssistantConfiguration.objects.get(seller=self.profile)
        with override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY):
            self.save_test_gemini_key(config)
        with patch(
            'chat.ai_assistant.generate_ai_reply_result',
            side_effect=[
                ('Shipping takes 3 to 5 business days.', False),
                ('Returns are accepted within 14 days.', False),
            ],
        ) as generate:
            response = self.client.post(reverse('ai_question_answers'), {
                'action': 'bulk_ai',
                'selected_questions': [first_key, second_key, 'not-a-question-from-this-store'],
            })
        self.assertRedirects(response, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        self.assertEqual(generate.call_count, 2)
        self.assertTrue(all(
            call.kwargs['allow_unmatched_documents']
            for call in generate.call_args_list
        ))
        saved.refresh_from_db()
        self.assertEqual(saved.answer_source, 'ai')
        self.assertEqual(
            StoreQuestionAnswer.objects.get(seller=self.profile, question_key=second_key).answer,
            'Returns are accepted within 14 days.',
        )
        self.assertEqual(StoreQuestionAnswer.objects.filter(seller=self.profile).count(), 2)

    def test_bulk_ai_unknown_answers_show_store_knowledge_guidance(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, question_key_for
        self.client.force_login(self.owner)
        AssistantConfiguration.objects.create(seller=self.profile, enabled=False)
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        question = 'What is the warranty?'
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='buyer',
            sender_name='Buyer',
            content=question,
        )
        key = question_key_for(question)
        with override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY):
            self.save_test_gemini_key(AssistantConfiguration.objects.get(seller=self.profile))
        with patch(
            'chat.ai_assistant.generate_ai_reply_result',
            return_value=("I don't have enough information to answer that.", True),
        ):
            response = self.client.post(reverse('ai_question_answers'), {
                'action': 'bulk_ai',
                'selected_questions': [key],
            }, follow=True)
        self.assertContains(response, 'could not be supported by your store information')
        self.assertContains(response, 'Private custom knowledge')

    def test_other_seller_cannot_save_answers_from_an_unowned_question(self):
        from chat.models import AssistantConfiguration, ChatMessage, Conversation, StoreQuestionAnswer, question_key_for
        other = User.objects.create_user(username='other-question-owner', password='test-password')
        conversation = Conversation.objects.create(
            seller=self.profile,
            buyer_name='Buyer',
            buyer_email='buyer@example.com',
        )
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='buyer',
            sender_name='Buyer',
            content='Private store question?',
        )
        AssistantConfiguration.objects.create(seller=other.profile, enabled=True)
        self.client.force_login(other)
        key = question_key_for('Private store question?')
        self.client.post(reverse('ai_question_answers'), {
            'action': f'save:{key}',
            f'answer_{key}': 'Unauthorized answer',
        })
        self.assertFalse(StoreQuestionAnswer.objects.exists())

    def test_invalid_pdf_upload_returns_a_form_error_without_creating_source(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from chat.models import StoreKnowledgeSource
        self.client.force_login(self.owner)
        response = self.client.post(reverse('ai_knowledge_add'), {
            'title': 'Broken PDF',
            'document': SimpleUploadedFile(
                'broken.pdf',
                b'%PDF-not a valid document',
                content_type='application/pdf',
            ),
        })
        self.assertRedirects(response, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        self.assertEqual(StoreKnowledgeSource.objects.count(), 0)

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_owner_can_generate_review_and_enable_pdf_faqs(self):
        import json
        from chat.ai_assistant import _knowledge_documents
        from chat.models import AssistantConfiguration, StoreFAQ, StoreKnowledgeSource
        self.client.force_login(self.owner)
        config = AssistantConfiguration.objects.create(seller=self.profile)
        self.save_test_gemini_key(config)
        source = StoreKnowledgeSource.objects.create(
            seller=self.profile,
            title='Shipping policy',
            source_type='pdf',
            source_filename='shipping.pdf',
            content='Orders ship within two business days. Delivery takes three to five days.',
        )
        response_body = json.dumps({
            'candidates': [{
                'content': {'parts': [{
                    'text': json.dumps({
                        'faqs': [
                            {
                                'question': 'When do orders ship?',
                                'answer': 'Orders ship within two business days.',
                            },
                            {
                                'question': 'How long does delivery take?',
                                'answer': 'Delivery takes three to five days.',
                            },
                            {
                                'question': 'Are delivery times listed in the policy?',
                                'answer': 'Yes, the policy lists shipping and delivery timelines.',
                            },
                        ],
                    }),
                }]},
            }],
        }).encode()
        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini:
            gemini.return_value.__enter__.return_value.read.return_value = response_body
            response = self.client.post(reverse('ai_pdf_faq_generate', args=[source.pk]))

        self.assertRedirects(response, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        faqs = list(StoreFAQ.objects.filter(knowledge_source=source))
        self.assertEqual(len(faqs), 3)
        faq = next(faq for faq in faqs if faq.question == 'When do orders ship?')
        self.assertEqual(faq.question, 'When do orders ship?')
        self.assertEqual(faq.answer, 'Orders ship within two business days.')
        self.assertFalse(faq.is_active)
        request = gemini.call_args.args[0]
        self.assertIn('orders ship within two business days', request.data.decode().lower())
        self.assertNotIn('test-key', request.full_url)

        settings_page = self.client.get(reverse('ai_assistant_settings'))
        self.assertContains(settings_page, 'Questions and answers from this PDF')
        self.assertContains(settings_page, 'When do orders ship?')
        self.assertContains(settings_page, 'Orders ship within two business days.')
        self.assertContains(settings_page, 'Review before using')
        self.assertContains(settings_page, 'Use in assistant')

        self.client.post(reverse('ai_pdf_faq_toggle', args=[faq.pk]))
        faq.refresh_from_db()
        self.assertTrue(faq.is_active)
        documents, _products = _knowledge_documents(self.profile)
        self.assertTrue(any(faq.question in item['text'] and faq.answer in item['text'] for item in documents))

        with patch('chat.ai_assistant.urllib.request.urlopen') as gemini:
            gemini.return_value.__enter__.return_value.read.return_value = response_body
            self.client.post(reverse('ai_pdf_faq_generate', args=[source.pk]))
        self.assertEqual(StoreFAQ.objects.filter(knowledge_source=source).count(), 3)

        settings_page = self.client.get(reverse('ai_assistant_settings'))
        self.assertContains(settings_page, 'pdf-faq-select-all')
        self.assertContains(settings_page, 'Use selected')
        self.assertContains(settings_page, 'Stop using selected')
        bulk_response = self.client.post(reverse('ai_pdf_faq_bulk'), {
            'action': 'activate',
            'faq_ids': [str(faq.pk)],
        })
        self.assertRedirects(
            bulk_response,
            reverse('ai_assistant_settings'),
            fetch_redirect_response=False,
        )
        faq.refresh_from_db()
        self.assertTrue(faq.is_active)

        bulk_response = self.client.post(reverse('ai_pdf_faq_bulk'), {
            'action': 'deactivate',
            'faq_ids': [str(faq.pk)],
        })
        faq.refresh_from_db()
        self.assertFalse(faq.is_active)

    def test_pdf_faq_generation_processes_entire_long_document_in_chunks(self):
        import json
        from chat.ai_assistant import generate_pdf_faq_suggestions
        from chat.models import AssistantConfiguration, StoreKnowledgeSource
        config = AssistantConfiguration.objects.create(seller=self.profile)
        source_text = ''.join(
            f'Section {number:04d}: ' + ('policy detail ' * 12) + '\n'
            for number in range(400)
        )
        source = StoreKnowledgeSource.objects.create(
            seller=self.profile,
            title='Long policy',
            source_type='pdf',
            content=source_text,
        )
        def result(question_number):
            return {
                'candidates': [{
                    'content': {'parts': [{
                        'text': json.dumps({
                            'faqs': [{
                                'question': f'Question {question_number}?',
                                'answer': f'Answer {question_number}.',
                            }],
                        }),
                    }]},
                }],
            }

        with patch(
            'chat.ai_assistant._call_gemini',
            side_effect=[result(1), result(2), result(3)],
        ) as gemini:
            suggestions = generate_pdf_faq_suggestions(config, source)

        self.assertEqual(gemini.call_count, 3)
        self.assertEqual(
            [faq['question'] for faq in suggestions],
            ['Question 1?', 'Question 2?', 'Question 3?'],
        )
        submitted_text = ''.join(
            call.args[2]['contents'][0]['parts'][0]['text'].split('<document>\n', 1)[1].split('\n</document>', 1)[0]
            for call in gemini.call_args_list
        )
        self.assertEqual(
            ''.join(submitted_text.split()),
            ''.join(source_text.split()),
        )

    def test_pdf_faq_generation_is_limited_to_its_owner(self):
        from chat.models import StoreKnowledgeSource
        source = StoreKnowledgeSource.objects.create(
            seller=self.profile,
            title='Shipping policy',
            source_type='pdf',
            content='Shipping facts.',
        )
        stranger = User.objects.create_user(username='pdf-faq-stranger', password='test-password')
        self.client.force_login(stranger)
        response = self.client.post(reverse('ai_pdf_faq_generate', args=[source.pk]))
        self.assertEqual(response.status_code, 404)

    def test_bundled_training_pdf_parses_220_faq_pairs(self):
        from chat.training import extract_training_pdf, parse_training_faqs
        self.profile.store_location = 'Lagos, Nigeria'
        self.profile.store_phone = '+234 800 000 0000'
        self.profile.store_contact_email = 'support@example.com'
        self.profile.store_hours = 'Mon-Sat, 9am-6pm'
        self.profile.store_currency = 'NGN'
        content = extract_training_pdf()
        faqs = parse_training_faqs(content, self.profile)
        self.assertEqual(len(faqs), 220)
        self.assertIn(
            'Lagos, Nigeria', '\n'.join(answer for _question, answer, _active in faqs)
        )
        self.assertIn('NGN', '\n'.join(answer for _question, answer, _active in faqs))

    @override_settings(GEMINI_ENCRYPTION_KEY=TEST_GEMINI_ENCRYPTION_KEY)
    def test_saving_gemini_key_ingests_training_once_per_seller(self):
        from chat.models import StoreFAQ, StoreKnowledgeSource
        from chat.training import TRAINING_PDF_TITLE
        self.profile.store_location = 'Lagos, Nigeria'
        self.profile.store_phone = '+234 800 000 0000'
        self.profile.store_contact_email = 'support@example.com'
        self.profile.store_hours = 'Mon-Sat, 9am-6pm'
        self.profile.store_currency = 'NGN'
        self.profile.save()
        self.client.force_login(self.owner)

        response = self.client.post(reverse('ai_assistant_settings'), {
            'enabled': 'on',
            'gemini_api_key': 'seller-private-key',
            'assistant_name': 'Store Assistant',
            'welcome_message': 'Hi!',
            'tone': 'friendly',
            'custom_instructions': '',
        })
        self.assertRedirects(response, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        source = StoreKnowledgeSource.objects.get(
            seller=self.profile,
            title=TRAINING_PDF_TITLE,
        )
        faqs = StoreFAQ.objects.filter(seller=self.profile, knowledge_source=source)
        self.assertGreaterEqual(faqs.count(), 220)
        self.assertTrue(faqs.filter(is_active=True).exists())
        self.assertTrue(faqs.filter(answer__contains='Lagos, Nigeria').exists())

        second = self.client.post(reverse('ai_assistant_settings'), {
            'enabled': 'on',
            'gemini_api_key': 'replacement-private-key',
            'assistant_name': 'Store Assistant',
            'welcome_message': 'Hi!',
            'tone': 'friendly',
            'custom_instructions': '',
        })
        self.assertRedirects(second, reverse('ai_assistant_settings'), fetch_redirect_response=False)
        self.assertEqual(StoreKnowledgeSource.objects.filter(seller=self.profile, title=TRAINING_PDF_TITLE).count(), 1)
        self.assertGreaterEqual(StoreFAQ.objects.filter(seller=self.profile, knowledge_source=source).count(), 220)

    @override_settings(PAYSTACK_SECRET_KEY='sk_test')
    @patch('payments.payout_services.create_subaccount')
    @patch('payments.payout_services.resolve_bank_account')
    @patch('payments.payout_views.resolve_bank_account')
    @patch('payments.payout_views.list_banks')
    def test_payout_account_requires_explicit_confirmation_before_subaccount_creation(self, list_banks, resolve_bank, service_resolve, create_subaccount):
        from cryptography.fernet import Fernet
        from payments.models import SellerPayoutAccount
        self.client.force_login(self.owner)
        list_banks.return_value = [{'code': '044', 'name': 'Access Bank'}]
        resolve_bank.return_value = {'account_name': 'Test Owner', 'bank_name': 'Access Bank'}
        service_resolve.return_value = {'account_name': 'Test Owner', 'bank_name': 'Access Bank'}
        create_subaccount.return_value = {'id': 123, 'subaccount_code': 'ACCT_test', 'active': True, 'account_name': 'Test Owner', 'settlement_bank': 'Access Bank'}
        with override_settings(PAYSTACK_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            response = self.client.post(reverse('payout_settings'), {
                'action': 'resolve',
                'bank_code': '044',
                'account_number': '1234567890',
                'business_name': 'Test Owner Store',
                'legal_business_name': 'Test Owner',
                'business_type': 'individual',
                'country_code': 'NG',
                'currency': 'NGN',
                'contact_name': 'Test Owner',
                'contact_email': 'owner@example.com',
                'contact_phone': '08000000000',
            })
            self.assertEqual(response.status_code, 302)
            account = SellerPayoutAccount.objects.get(seller=self.profile)
            self.assertEqual(account.status, 'unverified')
            self.assertEqual(account.subaccount_status, 'pending_confirmation')
            create_subaccount.assert_not_called()

            response = self.client.post(reverse('payout_settings'), {'action': 'confirm'})
            self.assertEqual(response.status_code, 302)
            account.refresh_from_db()
        self.assertEqual(account.status, 'verified')
        self.assertEqual(account.subaccount_status, 'active')
        self.assertEqual(account.subaccount_code, 'ACCT_test')
        self.assertEqual(create_subaccount.call_count, 1)
        provider_payload = create_subaccount.call_args.args[0]
        self.assertEqual(provider_payload['percentage_charge'], 5.0)
        self.assertEqual(provider_payload['metadata']['whosestore_seller_id'], self.profile.pk)
    def test_stripe_session_requires_matching_order_session_amount_and_currency(self):
        from payments.views import _stripe_session_matches_order
        order = Order.objects.create(product=self.product, buyer_email='buyer@example.com', buyer_name='Buyer', amount_paid=Decimal('40.00'), stripe_session_id='cs_order')
        valid = {'id': 'cs_order', 'amount_total': 4000, 'currency': 'usd'}
        self.assertTrue(_stripe_session_matches_order(valid, order))
        self.assertFalse(_stripe_session_matches_order({**valid, 'amount_total': 1}, order))
        self.assertFalse(_stripe_session_matches_order({**valid, 'currency': 'eur'}, order))
        self.assertFalse(_stripe_session_matches_order({**valid, 'id': 'attacker'}, order))


        form = AccountSettingsForm({'email': self.owner.email, 'theme': 'honey'}, user=self.owner)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn('accepted_payment_methods', form.fields)
        self.assertNotIn('payment_links', form.fields)
        profile = form.save()
        self.assertEqual(profile.accepted_payment_methods, 'paystack,stripe')

    def test_checkout_provider_is_selected_by_currency_not_seller_entered_labels(self):
        self.client.force_login(self.buyer)
        self.profile.accepted_payment_methods = 'paystack,paypal'
        self.profile.payment_instructions = 'Pay securely using Stripe or follow seller instructions.'
        self.profile.payment_links = 'PayPal | https://paypal.example/seller\nUnsafe | javascript:alert(1)'
        self.profile.save()
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'PayPal payment link')
        self.assertNotContains(response, 'javascript:alert')
        self.assertContains(response, 'Stripe checkout')

    def test_account_settings_persists_opening_and_closing_days(self):
        data = {
            'email': self.owner.email,
            'theme': 'honey',
            'store_open_day': 'monday',
            'store_close_day': 'friday',
            'store_hours': 'Monday – Friday, 9:00 AM – 5:00 PM',
        }
        form = AccountSettingsForm(data, user=self.owner)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.store_open_day, 'monday')
        self.assertEqual(self.profile.store_close_day, 'friday')
        self.assertEqual(self.profile.store_hours, data['store_hours'])

        incomplete = AccountSettingsForm(
            {'email': self.owner.email, 'theme': 'honey', 'store_open_day': 'monday'},
            user=self.owner,
        )
        self.assertFalse(incomplete.is_valid())

    def test_public_store_displays_saved_opening_and_closing_days(self):
        self.profile.store_open_day = 'monday'
        self.profile.store_close_day = 'friday'
        self.profile.store_hours = '9:00 AM – 5:00 PM'
        self.profile.save(update_fields=['store_open_day', 'store_close_day', 'store_hours'])
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Open days: Monday – Friday')
        self.assertContains(response, 'Hours: 9:00 AM – 5:00 PM')

    def test_checkout_does_not_use_seller_configured_offsite_payment_options(self):
        self.profile.accepted_payment_methods = 'paypal,bank_transfer'
        self.profile.save()
        self.product.currency = 'NGN'
        self.product.save(update_fields=['currency'])
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('checkout', args=[self.product.pk]), {'buyer_name': 'Buyer', 'buyer_email': 'buyer@example.com'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Order.objects.count(), 0)

    def test_custom_domain_only_serves_verified_active_pro_at_root(self):
        self.profile.is_premium = True
        self.profile.subscription_status = 'active'
        self.profile.save()
        CustomDomain.objects.create(profile=self.profile, domain='creator.example.com', is_verified=True)
        response = self.client.get('/', HTTP_HOST='creator.example.com')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.profile.display_name)

    def test_expired_pro_domain_is_not_served_but_record_is_preserved(self):
        self.profile.is_premium = False
        self.profile.subscription_status = 'canceled'
        self.profile.save()
        domain = CustomDomain.objects.create(profile=self.profile, domain='expired.example.com', is_verified=True)
        from accounts.feature_views import resolve_custom_domain
        request = type('Request', (), {'get_host': lambda self: 'expired.example.com'})()
        self.assertIsNone(resolve_custom_domain(request))
        self.assertTrue(CustomDomain.objects.filter(pk=domain.pk).exists())


    def test_public_profile_renders_subscriber_and_testimonial_section(self):
        self.profile.subscriber_form_enabled = True
        self.profile.save()
        Testimonial.objects.create(profile=self.profile, author_name='Client', quote='Approved by customer', is_public=True)
        response = self.client.get(reverse('public_profile', args=[self.profile.username_slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Stay in the loop')
        self.assertContains(response, 'Approved by customer')


class ProfessionalBuyerPrivilegesTests(TestCase):
    """Professional accounts get every buyer privilege/feature."""
    def setUp(self):
        self.professional = User.objects.create_user(username='pro-user', email='pro@example.com', password='test-password')
        self.professional.profile.account_type = 'professional'
        self.professional.profile.save()

    def test_professional_can_access_all_buyer_views(self):
        self.client.force_login(self.professional)
        for url in [reverse('buyer_dashboard'), reverse('buyer_orders'), reverse('buyer_payments'),
                    reverse('buyer_conversations'), reverse('buyer_invoices'), reverse('buyer_notifications')]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_professional_uses_professional_templates_and_buyer_uses_buyer_templates(self):
        self.client.force_login(self.professional)
        for url_name, template in [
            ('buyer_dashboard', 'professional/purchases.html'),
            ('buyer_orders', 'professional/orders.html'),
            ('buyer_payments', 'professional/payments.html'),
            ('buyer_conversations', 'professional/conversations.html'),
            ('buyer_invoices', 'professional/invoices.html'),
            ('buyer_notifications', 'professional/notifications.html'),
        ]:
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200, url_name)
            self.assertTemplateUsed(response, template)
        self.assertTemplateUsed(self.client.get(reverse('dashboard')), 'professional/dashboard.html')
        self.assertTemplateUsed(self.client.get(reverse('professional_ai_settings')), 'professional/ai_settings.html')

        buyer = User.objects.create_user(username='plain-buyer', email='plain-buyer@example.com', password='test-password')
        buyer.profile.account_type = 'buyer'
        buyer.profile.save()
        self.client.force_login(buyer)
        self.assertTemplateUsed(self.client.get(reverse('buyer_dashboard')), 'buyer/dashboard.html')
        self.assertTemplateUsed(self.client.get(reverse('buyer_orders')), 'buyer/orders.html')

        # Professionals have a single sidebar: professional/_professional_nav.html.
        # The legacy base.html professional aside must not render alongside it.
        self.client.force_login(self.professional)
        dashboard = self.client.get(reverse('dashboard'))
        self.assertContains(dashboard, 'id="professional-sidebar"')
        self.assertNotContains(dashboard, 'tracking-wider text-gray-400">Professional workspace')

        seller = User.objects.create_user(username='plain-seller', email='plain-seller@example.com', password='test-password')
        seller.profile.account_type = 'seller'
        seller.profile.save()
        self.client.force_login(seller)
        self.assertContains(self.client.get(reverse('dashboard')), 'Creator workspace')


class ProfessionalAITests(TestCase):
    """Professional AI is separate from store AI and answers from the resume."""
    def setUp(self):
        self.professional = User.objects.create_user(username='pro-ai', email='pro-ai@example.com', password='test-password')
        self.professional.profile.account_type = 'professional'
        self.professional.profile.save()
        self.config = ProfessionalAIConfig.objects.create(
            profile=self.professional.profile,
            assistant_name='Career Bot',
            tone='professional',
            human_handoff=True,
        )
        self.resume = ProfessionalResume.objects.create(
            profile=self.professional.profile,
            file='professional_resumes/test.pdf',
            extracted_text='I am a software engineer. Programming languages: Python, JavaScript, Go. I have 5 years of experience building web applications.',
        )
        self.conversation = Conversation.objects.create(
            seller=self.professional.profile,
            buyer_name='Visitor',
            buyer_email='visitor@example.com',
            subject='Career question',
            ai_enabled=True,
        )

    def save_pro_gemini_key(self, api_key='pro-key'):
        from chat.credentials import encrypt_gemini_api_key
        self.config.gemini_api_key_encrypted = encrypt_gemini_api_key(api_key)
        self.config.save(update_fields=['gemini_api_key_encrypted'])

    def fake_pro_gemini_reply(self, text):
        import json
        response_body = json.dumps({'candidates': [{'content': {'parts': [{'text': text}]}}]}).encode()
        response = patch('chat.ai_assistant.urllib.request.urlopen')
        mocked_request = response.start()
        mocked_request.return_value.__enter__.return_value.read.return_value = response_body
        self.addCleanup(response.stop)
        return mocked_request

    def test_professional_ai_answers_from_resume_not_store_context(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        self.save_pro_gemini_key()
        self.fake_pro_gemini_reply('I know Python, JavaScript, and Go.')
        answer, unanswered, _ = generate_ai_reply_with_recommendations(
            self.conversation, 'What programming languages do you know?', use_saved_answers=False,
        )
        self.assertFalse(unanswered)
        self.assertIn('Python', answer)
        self.assertIn('JavaScript', answer)

    def test_professional_ai_hands_over_when_unanswered(self):
        from chat.ai_assistant import generate_ai_reply_with_recommendations
        self.save_pro_gemini_key()
        self.fake_pro_gemini_reply("I don't have enough information to answer that from this professional's records.")
        answer, unanswered, _ = generate_ai_reply_with_recommendations(
            self.conversation, 'What is your salary expectation?', use_saved_answers=False,
        )
        self.assertTrue(unanswered)

    def test_professional_messages_page_lists_guest_chats_and_seller_ai_chats(self):
        from products.models import Product
        seller = User.objects.create_user(username='pro-message-seller', email='seller@example.com', password='test-password')
        seller.profile.store_visible = True
        seller.profile.save(update_fields=['store_visible'])
        product = Product.objects.create(profile=seller.profile, title='Seller AI item', description='Item details')
        buyer_thread = Conversation.objects.create(
            seller=seller.profile,
            buyer_name='Portfolio Owner',
            buyer_email=self.professional.email,
            product=product,
            subject='Question for seller AI',
        )
        guest_thread = self.conversation
        guest_thread.buyer_email = 'portfolio-visitor@example.com'
        guest_thread.buyer_name = 'Portfolio Visitor'
        guest_thread.save(update_fields=['buyer_email', 'buyer_name'])

        self.client.force_login(self.professional)
        response = self.client.get(reverse('buyer_conversations'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Question for seller AI')
        self.assertContains(response, 'Career question')
        self.assertContains(response, 'Portfolio AI guest')
        self.assertContains(response, reverse('buyer_chat', args=[buyer_thread.buyer_token]))
        self.assertContains(response, reverse('seller_chat', args=[guest_thread.pk]))

    def test_professional_owner_reply_is_saved_as_owner_not_guest(self):
        self.client.force_login(self.professional)

        page = self.client.get(reverse('seller_chat', args=[self.conversation.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Reply as portfolio owner')
        self.assertNotContains(page, 'Ask store AI privately')

        response = self.client.post(reverse('seller_chat', args=[self.conversation.pk]), {
            'action': 'send_reply',
            'content': 'Thanks for reaching out. I will follow up shortly.',
        })

        self.assertRedirects(response, reverse('seller_chat', args=[self.conversation.pk]), fetch_redirect_response=False)
        owner_reply = self.conversation.messages.latest('created_at')
        self.assertEqual(owner_reply.sender_type, 'seller')
        self.assertEqual(owner_reply.sender_name, self.professional.profile.display_name)
        self.assertEqual(owner_reply.content, 'Thanks for reaching out. I will follow up shortly.')
        self.conversation.refresh_from_db()
        self.assertFalse(self.conversation.ai_enabled)
        self.assertTrue(self.conversation.handoff_requested)

        page = self.client.get(reverse('seller_chat', args=[self.conversation.pk]))
        self.assertContains(page, 'You (portfolio owner)')
        self.assertContains(page, 'Thanks for reaching out. I will follow up shortly.')

    def test_professional_ai_settings_view_saves_config(self):
        self.client.force_login(self.professional)
        response = self.client.post(reverse('professional_ai_settings'), {
            'action': 'save_config',
            'enabled': 'on',
            'assistant_name': 'Pro Helper',
            'tone': 'friendly',
            'welcome_message': 'Hi, ask me about my career.',
            'human_handoff': 'on',
            'custom_instructions': 'Be concise.',
        })
        self.assertRedirects(response, reverse('professional_ai_settings'), fetch_redirect_response=False)
        self.config.refresh_from_db()
        self.assertTrue(self.config.enabled)
        self.assertEqual(self.config.assistant_name, 'Pro Helper')
        self.assertEqual(self.config.tone, 'friendly')
        self.assertTrue(self.config.human_handoff)

    def test_professional_ai_settings_view_requires_professional_account(self):
        seller = User.objects.create_user(username='seller-ai', email='seller-ai@example.com', password='test-password')
        seller.profile.account_type = 'seller'
        seller.profile.save()
        self.client.force_login(seller)
        response = self.client.get(reverse('professional_ai_settings'))
        self.assertEqual(response.status_code, 403)

