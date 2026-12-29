from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import QueryDict
from django.test import override_settings
from django.utils.datastructures import MultiValueDict
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from products.forms import ProductForm
from products.models import (
    Order,
    OrderItem,
    Product,
    ProductBookmark,
    ProductImage,
    ProductOption,
    ProductSearchEvent,
    Review,
)
from products.order_utils import create_order_with_items, parse_lines, save_order_items, save_product_options
from products.storage import product_image_url
from chat.models import Conversation


class ProductImageUploadTests(TestCase):
    def make_png(self, name='test-image.png', size=(2000, 1000)):
        output = BytesIO()
        Image.new('RGB', size, color=(200, 80, 20)).save(output, format='PNG')
        return SimpleUploadedFile(name, output.getvalue(), content_type='image/png')

    def form_data(self):
        return {
            'title': 'Image product',
            'description': 'A product with images',
            'category': 'other',
            'product_type': 'digital',
            'price': '10.00',
            'currency': 'USD',
            'shipping_fee': '0',
            'inventory_count': '10',
            'is_active': 'on',
        }

    def test_product_images_are_resized_and_converted_to_webp(self):
        form = ProductForm(
            self.form_data(),
            files=MultiValueDict({'product_images': [self.make_png()]}),
        )

        self.assertTrue(form.is_valid(), form.errors)
        optimized = form.cleaned_data['product_images'][0]
        with Image.open(optimized) as image:
            self.assertEqual(image.format, 'WEBP')
            self.assertLessEqual(max(image.size), 1600)
        self.assertTrue(optimized.name.endswith('.webp'))

    def test_product_image_count_includes_existing_cover_and_gallery(self):
        seller = User.objects.create_user(username='image-limit-seller', password='test-password')
        product = Product.objects.create(
            profile=seller.profile,
            title='Existing product',
            description='Has three gallery images and a cover',
        )
        ProductImage.objects.bulk_create([
            ProductImage(product=product, position=position)
            for position in range(3)
        ])
        product.thumbnail = 'legacy-cover.webp'
        form = ProductForm(
            self.form_data(),
            files=MultiValueDict({'product_images': [self.make_png()]}),
            instance=product,
        )

        self.assertFalse(form.is_valid())
        self.assertIn('up to 4 images total', str(form.errors['product_images']))

    def test_product_image_model_enforces_four_image_limit(self):
        seller = User.objects.create_user(username='image-model-limit-seller', password='test-password')
        product = Product.objects.create(
            profile=seller.profile,
            title='Four images',
            description='Has four gallery images',
        )
        ProductImage.objects.bulk_create([
            ProductImage(product=product, position=position)
            for position in range(4)
        ])

        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=product, position=4)

    def test_product_detail_renders_every_gallery_image_as_a_selectable_thumbnail(self):
        seller = User.objects.create_user(username='image-gallery-seller', password='test-password')
        product = Product.objects.create(
            profile=seller.profile,
            title='Gallery product',
            description='Product with a full gallery',
        )
        ProductImage.objects.bulk_create([
            ProductImage(product=product, position=position, image=f'product-images/{position}.webp')
            for position in range(4)
        ])

        with patch(
            'products.models.product_image_url',
            side_effect=lambda image: f'https://cdn.example/{image.name}',
        ):
            response = self.client.get(reverse('product_detail', args=[product.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.count(b'<button type="button" data-gallery-thumb'), 4)
        for position in range(4):
            self.assertContains(response, f'https://cdn.example/product-images/{position}.webp')

    @override_settings(CLOUDINARY_STORAGE={
        'CLOUD_NAME': 'test-cloud',
        'API_KEY': 'test-key',
        'API_SECRET': 'test-secret',
    })
    def test_cloudinary_image_urls_apply_size_and_auto_quality_transformations(self):
        from unittest.mock import patch
        from types import SimpleNamespace

        with patch('cloudinary.utils.cloudinary_url', return_value=('https://cdn.example/image', {})) as build_url:
            result = product_image_url(SimpleNamespace(name='product-images/item.webp'))

        self.assertEqual(result, 'https://cdn.example/image')
        build_url.assert_called_once_with(
            'media/product-images/item',
            resource_type='image',
            width=1600,
            height=1600,
            crop='limit',
            quality='auto',
            fetch_format='auto',
            secure=True,
        )

        with patch('cloudinary.utils.cloudinary_url', return_value=('https://cdn.example/image', {})) as build_url:
            result = product_image_url(SimpleNamespace(name='media/product-images/item_abc123'))

        self.assertEqual(result, 'https://cdn.example/image')
        build_url.assert_called_once_with(
            'media/product-images/item_abc123',
            resource_type='image',
            width=1600,
            height=1600,
            crop='limit',
            quality='auto',
            fetch_format='auto',
            secure=True,
        )


class OrderLineAndTrackingTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='line-item-seller', password='test-password')
        self.buyer = User.objects.create_user(
            username='line-item-buyer',
            email='buyer@example.com',
            password='test-password',
        )
        self.product = Product.objects.create(
            profile=self.seller.profile,
            title='Color and size item',
            description='Physical item',
            product_type='physical',
            price=Decimal('12.50'),
            inventory_count=10,
        )
        self.red = ProductOption.objects.create(
            product=self.product,
            kind=ProductOption.Kind.COLOR,
            label='Red',
            stock=5,
        )
        ProductOption.objects.create(
            product=self.product,
            kind=ProductOption.Kind.SIZE,
            label='M',
            stock=4,
        )

    def test_parse_lines_validates_and_merges_variant_quantities(self):
        data = QueryDict('', mutable=True)
        data.setlist('line_color', ['Red', 'Red'])
        data.setlist('line_size', ['M', 'M'])
        data.setlist('line_qty', ['1', '2'])

        self.assertEqual(parse_lines(type('Request', (), {'POST': data})(), self.product), [('Red', 'M', 3)])

    def test_product_detail_renders_variant_and_quantity_checkout_controls(self):
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="lines"')
        self.assertContains(response, 'data-colors=')
        self.assertContains(response, 'data-sizes=')
        self.assertContains(response, 'id="add-line"')
        self.assertContains(response, 'JSON.parse(linesBox.dataset.colors')
        self.assertEqual([option.label for option in response.context['color_options']], ['Red'])
        self.assertEqual([option.label for option in response.context['size_options']], ['M'])

    def test_checkout_requires_login(self):
        response = self.client.post(
            reverse('checkout', args=[self.product.pk]),
            {'buyer_name': 'Buyer', 'buyer_email': self.buyer.email},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)
        self.assertFalse(Order.objects.exists())

    def test_parse_lines_rejects_invalid_values_and_stock(self):
        data = QueryDict('', mutable=True)
        data.setlist('line_color', ['Blue'])
        data.setlist('line_size', ['M'])
        data.setlist('line_qty', ['1'])
        with self.assertRaisesMessage(ValueError, 'Choose a valid color.'):
            parse_lines(type('Request', (), {'POST': data})(), self.product)

        data.setlist('line_color', ['Red'])
        data.setlist('line_size', ['M'])
        data.setlist('line_qty', ['5'])
        with self.assertRaisesMessage(ValueError, 'Not enough stock for M.'):
            parse_lines(type('Request', (), {'POST': data})(), self.product)

    def test_order_items_snapshot_price_options_and_quantity(self):
        order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('37.50'),
        )

        save_order_items(order, self.product, [('Red', 'M', 3)])

        item = order.items.get()
        self.assertEqual(item.product_id, self.product.pk)
        self.assertEqual(item.color, 'Red')
        self.assertEqual(item.size, 'M')
        self.assertEqual(item.quantity, 3)
        self.assertEqual(item.unit_price, Decimal('12.50'))

    def test_order_creation_rolls_back_if_order_items_cannot_be_saved(self):
        from unittest.mock import patch

        with patch(
            'products.order_utils.save_order_items',
            side_effect=RuntimeError('Unable to persist order items'),
        ):
            with self.assertRaisesMessage(RuntimeError, 'Unable to persist order items'):
                create_order_with_items(
                    self.product,
                    [('Red', 'M', 2)],
                    buyer_email=self.buyer.email,
                    buyer_name='Buyer',
                    amount_paid=Decimal('25.00'),
                )

        self.assertFalse(Order.objects.filter(buyer_email=self.buyer.email).exists())

    def test_product_options_are_saved_from_existing_management_form_fields(self):
        data = QueryDict('', mutable=True)
        data['options_form'] = '1'
        data.setlist('color_label', ['Navy'])
        data.setlist('color_hex', ['#112233'])
        data.setlist('size_label', ['L'])

        save_product_options(self.product, data)

        self.assertTrue(self.product.options.filter(kind='color', label='Navy', color_hex='#112233').exists())
        self.assertTrue(self.product.options.filter(kind='size', label='L').exists())
        self.assertFalse(self.product.options.filter(pk=self.red.pk).exists())

    def test_buyer_order_detail_is_scoped_to_logged_in_email(self):
        order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('12.50'),
            is_paid=True,
        )
        OrderItem.objects.create(order=order, product=self.product, unit_price=self.product.price)
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('order_detail', args=[order.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Order #')
        self.assertContains(response, 'Payment confirmed')

        other_order = Order.objects.create(
            product=self.product,
            buyer_email='other@example.com',
            buyer_name='Other Buyer',
            amount_paid=Decimal('12.50'),
        )
        self.assertEqual(self.client.get(reverse('order_detail', args=[other_order.pk])).status_code, 404)

    def test_product_detail_shows_only_signed_in_buyers_purchase_history_and_tracking(self):
        order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('37.50'),
            is_paid=True,
            status='shipped',
            carrier='DHL',
            tracking_number='TRACK123',
            tracking_url='https://carrier.example/track/TRACK123',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            color='Red',
            size='M',
            quantity=3,
            unit_price=self.product.price,
        )
        Order.objects.create(
            product=self.product,
            buyer_email='other@example.com',
            buyer_name='Other Buyer',
            amount_paid=Decimal('12.50'),
        )
        other_product = Product.objects.create(
            profile=self.seller.profile,
            title='Different product',
            description='Not this product',
            product_type='physical',
        )
        Order.objects.create(
            product=other_product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('12.50'),
        )
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('product_detail', args=[self.product.pk]))

        self.assertEqual(response.status_code, 200)
        history = response.context['product_purchase_history']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['order'].pk, order.pk)
        self.assertContains(response, 'Purchase history &amp; tracking')
        self.assertContains(response, 'Order #{}'.format(order.pk))
        self.assertContains(response, 'Qty 3')
        self.assertContains(response, 'TRACK123')
        self.assertContains(response, 'Preparing your order')
        self.assertNotContains(response, 'Other Buyer')
        self.assertNotContains(response, 'Different product')

    def test_anonymous_product_detail_does_not_render_purchase_history(self):
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Purchase history &amp; tracking')

    def test_paid_order_consumes_requested_product_and_variant_stock(self):
        order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('37.50'),
        )
        save_order_items(order, self.product, [('Red', 'M', 3)])

        from payments.views import _confirm_paid_order
        confirmed = _confirm_paid_order(order)

        self.product.refresh_from_db()
        self.red.refresh_from_db()
        size = self.product.options.get(kind=ProductOption.Kind.SIZE, label='M')
        self.assertTrue(confirmed.is_paid)
        self.assertEqual(confirmed.status, 'paid')
        self.assertIsNotNone(confirmed.paid_at)
        self.assertEqual(self.product.inventory_count, 7)
        self.assertEqual(self.red.stock, 2)
        self.assertEqual(size.stock, 1)

    def test_seller_can_add_tracking_and_advance_fulfillment_status(self):
        order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('12.50'),
            is_paid=True,
        )
        self.client.force_login(self.seller)

        response = self.client.post(reverse('update_order_shipping', args=[order.pk]), {
            'fulfillment_status': 'out_for_delivery',
            'tracking_carrier': 'DHL',
            'tracking_number': 'TRACK123',
            'tracking_url': 'https://carrier.example/track/TRACK123',
        })

        self.assertRedirects(response, reverse('sales_dashboard'))
        order.refresh_from_db()
        self.assertEqual(order.status, 'out_for_delivery')
        self.assertEqual(order.carrier, 'DHL')
        self.assertEqual(order.tracking_number, 'TRACK123')
        self.assertEqual(order.tracking_url, 'https://carrier.example/track/TRACK123')
        self.assertEqual(order.fulfillment_status, 'out_for_delivery')


class SalesDashboardMetricsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='seller', password='test-password')
        self.profile = self.user.profile
        self.product = Product.objects.create(
            profile=self.profile,
            title='Paid item',
            description='Digital item',
            product_type='physical',
            price=Decimal('20.00'),
        )
        self.second_product = Product.objects.create(
            profile=self.profile,
            title='Another item',
            description='Digital item',
            price=Decimal('30.00'),
        )
        self.client.force_login(self.user)

    def make_order(self, product, amount, *, is_paid=True, fulfillment_status='unfulfilled', created_at=None):
        order = Order.objects.create(
            product=product,
            buyer_email=f'buyer-{Order.objects.count()}@example.com',
            buyer_name='Buyer',
            amount_paid=Decimal(amount),
            is_paid=is_paid,
            fulfillment_status=fulfillment_status,
        )
        if created_at:
            Order.objects.filter(pk=order.pk).update(created_at=created_at)
        return order

    def test_revenue_average_and_fulfillment_metrics_exclude_pending(self):
        self.make_order(self.product, '20.00')
        self.make_order(self.product, '30.00', fulfillment_status='shipped')
        self.make_order(self.product, '0.00', fulfillment_status='delivered')  # Free claims have no revenue.
        self.make_order(self.product, '99.00', is_paid=False)

        response = self.client.get(reverse('sales_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_revenue'], Decimal('50.00'))
        self.assertEqual(response.context['total_sales_count'], 3)
        self.assertEqual(response.context['avg_order_value'], Decimal('25.00'))
        self.assertEqual(response.context['pending_fulfillment_count'], 1)
        self.assertContains(response, 'USD 50.00')
        self.assertContains(response, 'USD 25.00')
        self.assertContains(response, 'Awaiting Shipping')

    def test_revenue_kpis_follow_product_and_period_filters(self):
        self.make_order(self.product, '20.00')
        self.make_order(self.second_product, '35.00')
        old_order = self.make_order(self.product, '100.00')
        Order.objects.filter(pk=old_order.pk).update(created_at=timezone.now() - timedelta(days=40))

        response = self.client.get(reverse('sales_dashboard'), {'period': '30d', 'product': self.product.pk})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_revenue'], Decimal('20.00'))
        self.assertEqual(response.context['total_sales_count'], 1)
        self.assertEqual(response.context['avg_order_value'], Decimal('20.00'))

    def test_revenue_kpis_only_include_current_sellers_orders(self):
        self.make_order(self.product, '20.00')
        other_user = User.objects.create_user(username='other-seller', password='test-password')
        other_product = Product.objects.create(
            profile=other_user.profile,
            title='Other seller item',
            description='Digital item',
            price=Decimal('500.00'),
        )
        self.make_order(other_product, '500.00')

        response = self.client.get(reverse('sales_dashboard'))

        self.assertEqual(response.context['total_revenue'], Decimal('20.00'))
        self.assertEqual(response.context['total_sales_count'], 1)

    def test_empty_dashboard_has_zeroed_metrics(self):
        response = self.client.get(reverse('sales_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_revenue'], Decimal('0.00'))
        self.assertEqual(response.context['total_sales_count'], 0)
        self.assertEqual(response.context['avg_order_value'], Decimal('0.00'))
        self.assertEqual(response.context['pending_fulfillment_count'], 0)


class BuyerDashboardPortalTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='seller_user', email='seller@example.com', password='password123')
        self.product = Product.objects.create(
            profile=self.seller.profile,
            title='E-Book Guide',
            description='A helpful guide',
            price=Decimal('15.00'),
            product_type='digital',
        )
        self.buyer_email = 'customer@example.com'
        self.buyer = User.objects.create_user(
            username='customer-buyer',
            email=self.buyer_email,
            password='password123',
        )
        self.buyer.profile.account_type = 'buyer'
        self.buyer.profile.save(update_fields=['account_type'])
        self.order = Order.objects.create(
            product=self.product,
            buyer_email=self.buyer_email,
            buyer_name='John Customer',
            amount_paid=Decimal('15.00'),
            is_paid=True,
        )

    def test_buyer_views_render_without_email(self):
        self.client.force_login(self.buyer)
        views = [
            'buyer_dashboard',
            'buyer_orders',
            'buyer_payments',
            'buyer_conversations',
            'buyer_invoices',
            'buyer_notifications',
        ]
        for v in views:
            resp = self.client.get(reverse(v))
            self.assertEqual(resp.status_code, 200, f"{v} failed without email")

    def test_buyer_dashboard_with_email_finds_orders(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse('buyer_dashboard'), {'email': self.buyer_email})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['order_count'], 1)
        self.assertEqual(resp.context['total_spent'], Decimal('15.00'))
        self.assertContains(resp, 'E-Book Guide')

    def test_buyer_pages_render_conversation_chat_links(self):
        conversation = Conversation.objects.create(
            seller=self.seller.profile,
            buyer_name='John Customer',
            buyer_email=self.buyer_email,
            product=self.product,
            subject='Inquiry about E-Book Guide',
        )
        chat_url = reverse('buyer_chat', args=[conversation.buyer_token])
        self.client.force_login(self.buyer)

        dashboard = self.client.get(reverse('buyer_dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, chat_url)

        conversations = self.client.get(reverse('buyer_conversations'))
        self.assertEqual(conversations.status_code, 200)
        self.assertContains(conversations, chat_url)

    def test_buyer_orders_view_with_email(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse('buyer_orders'), {'email': self.buyer_email})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['orders']), 1)
        self.assertContains(resp, 'E-Book Guide')

    def test_buyer_notifications_synthesises_order_updates(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse('buyer_notifications'), {'email': self.buyer_email})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(len(resp.context['notifications']) >= 1)
        self.assertContains(resp, 'Order confirmed: E-Book Guide')

    def test_buyer_dashboard_auto_populates_authenticated_user_email(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse('buyer_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['email'], self.buyer_email)
        self.assertEqual(resp.context['order_count'], 1)
        self.assertContains(resp, 'Buyer Account')
        self.assertNotContains(resp, '>Creator Hub</p>')
        self.assertContains(resp, '>My Account</div>')
        self.assertNotContains(resp, '>Creator workspace</div>')
        self.assertNotContains(resp, '>Bio Links</a>')

    def test_buyer_can_browse_and_search_products_and_stores(self):
        self.client.force_login(self.buyer)

        products_response = self.client.get(
            reverse('explore_products'),
            {'q': 'E-Book Guide'},
        )
        self.assertEqual(products_response.status_code, 200)
        self.assertContains(products_response, 'E-Book Guide')
        self.assertContains(products_response, 'Browse Products')
        self.assertContains(products_response, 'aria-current="page"')
        self.assertContains(products_response, 'Explore Stores')

        stores_response = self.client.get(
            reverse('explore_stores'),
            {'q': self.seller.profile.username_slug},
        )
        self.assertEqual(stores_response.status_code, 200)
        self.assertContains(stores_response, self.seller.profile.username_slug)
        self.assertContains(stores_response, 'Explore Stores')
        self.assertContains(stores_response, 'aria-current="page"')
        self.assertContains(stores_response, 'Browse Products')

    def test_product_discovery_view_exposes_approved_rating_aggregates(self):
        Review.objects.create(
            product=self.product,
            reviewer_name='First reviewer',
            reviewer_email='first@example.com',
            rating=5,
            comment='Excellent',
            is_approved=True,
        )
        Review.objects.create(
            product=self.product,
            reviewer_name='Second reviewer',
            reviewer_email='second@example.com',
            rating=4,
            comment='Very good',
            is_approved=True,
        )
        Review.objects.create(
            product=self.product,
            reviewer_name='Pending reviewer',
            reviewer_email='pending@example.com',
            rating=1,
            comment='Awaiting moderation',
            is_approved=False,
        )

        response = self.client.get(reverse('explore_products'), {'q': self.product.title})

        self.assertEqual(response.status_code, 200)
        discovered_product = response.context['page_obj'].object_list[0]
        self.assertEqual(discovered_product.avg_rating, 4.5)
        self.assertEqual(discovered_product.review_count, 2)
        self.assertContains(response, '4.5')
        self.assertContains(response, '(2)')
        self.assertNotContains(response, 'Awaiting moderation')

    def test_seller_sidebar_is_exclusive_to_seller_accounts(self):
        seller = User.objects.create_user(
            username='sidebar-seller',
            email='sidebar-seller@example.com',
            password='password123',
        )
        self.client.force_login(seller)
        seller_response = self.client.get(reverse('dashboard'))
        self.assertContains(seller_response, '>Creator workspace</div>')
        self.assertNotContains(seller_response, '>My Account</div>')
        self.assertContains(seller_response, '>Bio Links</a>')

        self.client.force_login(self.buyer)
        buyer_response = self.client.get(reverse('buyer_dashboard'))
        self.assertContains(buyer_response, '>My Account</div>')
        self.assertNotContains(buyer_response, '>Creator workspace</div>')
        self.assertNotContains(buyer_response, '>Bio Links</a>')

    def test_buyer_portal_requires_buyer_login_and_ignores_other_email(self):
        response = self.client.get(reverse('buyer_dashboard'), {'email': self.buyer_email})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(f"{reverse('login')}?next="))
        self.client.force_login(self.buyer)
        response = self.client.get(
            reverse('buyer_dashboard'),
            {'email': 'someone-elses@example.com'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['email'], self.buyer_email)
        self.assertContains(response, 'E-Book Guide')
        self.assertNotContains(response, 'someone-elses@example.com')

    def test_seller_cannot_open_buyer_portal_and_buyer_cannot_open_seller_catalog(self):
        self.client.force_login(self.seller)
        self.assertEqual(self.client.get(reverse('buyer_dashboard')).status_code, 403)
        self.assertEqual(self.client.get(reverse('manage_products')).status_code, 200)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('manage_products')).status_code, 403)
        self.assertEqual(self.client.get(reverse('buyer_dashboard')).status_code, 200)

    def test_buyer_purchase_lookup_requires_buyer_login_and_ignores_email_query(self):
        response = self.client.get(
            reverse('buyer_purchases'),
            {'email': self.buyer_email},
        )
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.buyer)
        response = self.client.get(
            reverse('buyer_purchases'),
            {'email': 'someone-elses@example.com'},
        )
        self.assertRedirects(response, reverse('buyer_purchases'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('buyer_purchases')).status_code, 200)

    def test_purchase_back_urls_never_include_email_and_reject_external_referrers(self):
        order = Order.objects.create(
            product=self.product,
            buyer=self.buyer,
            buyer_email=self.buyer.email,
            buyer_name='Buyer',
            amount_paid=Decimal('12.50'),
            is_paid=True,
        )
        self.client.force_login(self.buyer)
        purchases = self.client.get(reverse('buyer_purchases'))
        self.assertEqual(purchases.status_code, 200)
        self.assertContains(purchases, 'Back')
        self.assertNotContains(purchases, '?email=')

        detail = self.client.get(
            reverse('buyer_order_detail', args=[order.download_token]),
            HTTP_REFERER='https://attacker.example/collect?email=buyer%40example.com',
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.context['back_url'], reverse('buyer_purchases'))
        self.assertNotIn('email=', detail.context['back_url'])

    def test_buyer_order_detail_is_scoped_to_logged_in_email(self):
        self.client.logout()
        for route_name in ('manage_products', 'manage_links', 'seller_inbox', 'payout_settings'):
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 302, route_name)
            self.assertTrue(response.url.startswith(reverse('login')), route_name)

    def test_purchase_confirmation_triggers_buyer_and_seller_emails(self):
        from unittest.mock import patch
        from payments.views import _confirm_paid_order

        new_order = Order.objects.create(
            product=self.product,
            buyer_email='newbuyer@example.com',
            buyer_name='New Buyer',
            amount_paid=Decimal('15.00'),
            is_paid=False,
        )

        with patch('payments.views.send_mail') as mock_send_mail:
            confirmed = _confirm_paid_order(new_order)
            new_order.refresh_from_db()
            self.assertTrue(new_order.is_paid)
            # Both buyer and seller should receive emails
            self.assertEqual(mock_send_mail.call_count, 2)
            recipient_lists = [call.kwargs.get('recipient_list') or call.args[3] for call in mock_send_mail.call_args_list]
            self.assertIn(['newbuyer@example.com'], recipient_lists)
            self.assertIn([self.seller.email], recipient_lists)


class ProductDiscoveryTests(TestCase):
    def setUp(self):
        self.visitor = User.objects.create_user(
            username='discovery-visitor',
            email='visitor@example.com',
            password='test-password',
        )
        self.store_owner = User.objects.create_user(
            username='discovery-store',
            email='store@example.com',
            password='test-password',
        )
        self.store_product = Product.objects.create(
            profile=self.store_owner.profile,
            title='Handmade clothes',
            description='Clothing from the store',
            category='clothing',
        )

    def make_product(self, username, title, category='other'):
        seller = User.objects.create_user(username=username, password='test-password')
        return Product.objects.create(
            profile=seller.profile,
            title=title,
            description=f'{title} description',
            category=category,
        )

    def make_review(self, product, rating, *, approved=True):
        return Review.objects.create(
            product=product,
            reviewer_name='Customer',
            reviewer_email=f'reviewer-{Review.objects.count()}@example.com',
            rating=rating,
            comment='Customer review',
            is_approved=approved,
        )

    def test_profile_discovery_cards_render_uploaded_gallery_images(self):
        top_rated = self.make_product('image-rated-seller', 'Rated image item', 'clothing')
        recommended = self.make_product('image-recommended-seller', 'Recommended image item', 'clothing')
        self.make_review(top_rated, 5)

        image_bytes = BytesIO()
        Image.new('RGB', (32, 32), color=(200, 80, 20)).save(image_bytes, format='WEBP')
        media_root = TemporaryDirectory()
        self.addCleanup(media_root.cleanup)

        with override_settings(MEDIA_ROOT=media_root.name):
            rated_image = ProductImage.objects.create(
                product=top_rated,
                image=SimpleUploadedFile('rated.webp', image_bytes.getvalue(), content_type='image/webp'),
            )
            image_bytes.seek(0)
            recommended_image = ProductImage.objects.create(
                product=recommended,
                image=SimpleUploadedFile('recommended.webp', image_bytes.getvalue(), content_type='image/webp'),
            )
            try:
                response = self.client.get(
                    reverse('public_profile', args=[self.store_owner.profile.username_slug])
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, rated_image.optimized_url)
                self.assertContains(response, recommended_image.optimized_url)
            finally:
                rated_image.image.delete(save=False)
                recommended_image.image.delete(save=False)

    def test_public_profile_shows_related_approved_top_rated_and_personalized_products(self):
        top_rated = self.make_product('rated-clothing', 'Top clothing', 'clothing')
        lower_rated = self.make_product('other-clothing', 'Other clothing', 'clothing')
        searched_product = self.make_product('camera-seller', 'Camera lens', 'electronics')
        self.make_review(top_rated, 5)
        self.make_review(top_rated, 5)
        self.make_review(lower_rated, 3)
        self.make_review(lower_rated, 5, approved=False)
        unrelated_top_rated = self.make_product('rated-electronics', 'Top electronics', 'electronics')
        self.make_review(unrelated_top_rated, 5)
        ProductBookmark.objects.create(user=self.visitor, product=searched_product)
        ProductSearchEvent.objects.create(user=self.visitor, query='camera lens')
        self.client.force_login(self.visitor)

        response = self.client.get(reverse('public_profile', args=[self.store_owner.profile.username_slug]))

        self.assertEqual(response.status_code, 200)
        rated_products = response.context['top_rated_products']
        rated_ids = [product.pk for product in rated_products]
        recommended_ids = [product.pk for product in response.context['recommended_products']]
        self.assertEqual(rated_ids[0], top_rated.pk)
        self.assertEqual(rated_products[0].public_average_rating, 5)
        self.assertEqual(rated_products[0].public_review_count, 2)
        self.assertNotIn(unrelated_top_rated.pk, rated_ids)
        self.assertIn(searched_product.pk, recommended_ids)
        self.assertNotIn(top_rated.pk, recommended_ids)
        self.assertIn(searched_product.pk, response.context['bookmarked_product_ids'])
        self.assertContains(response, 'Top rated products')
        self.assertContains(response, 'Recommended for you')

    def test_public_profile_shows_top_rated_and_recommendation_sections_when_empty(self):
        response = self.client.get(
            reverse('public_profile', args=[self.store_owner.profile.username_slug])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Top rated products')
        self.assertContains(response, 'No reviewed products in these categories yet.')
        self.assertContains(response, 'Recommended for you')
        self.assertContains(response, 'No matching recommendations are available yet.')

    def test_public_store_profile_renders_achievement_badges(self):
        from discovery.models import RankingBadge

        RankingBadge.objects.create(
            entity_type='store',
            entity_id=self.store_owner.profile.pk,
            badge_type=RankingBadge.BADGE_TOP_RATED,
        )

        response = self.client.get(
            reverse('public_profile', args=[self.store_owner.profile.username_slug])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Store achievements')
        self.assertContains(response, 'Top Rated')
        self.assertContains(response, 'store-achievements-toggle')

    def test_product_search_is_recorded_for_logged_in_and_anonymous_visitors(self):
        self.client.force_login(self.visitor)
        response = self.client.get(reverse('explore_products'), {'q': 'camera lens'})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            ProductSearchEvent.objects.filter(user=self.visitor, query='camera lens').exists()
        )

        anonymous_client = self.client_class()
        anonymous_response = anonymous_client.get(
            reverse('explore_products'),
            {'q': 'handmade shoes'},
        )
        self.assertEqual(anonymous_response.status_code, 200)
        anonymous_event = ProductSearchEvent.objects.get(query='handmade shoes')
        self.assertIsNone(anonymous_event.user)
        self.assertEqual(anonymous_event.session_key, anonymous_client.session.session_key)

    def test_bookmark_toggle_and_saved_products_page(self):
        product = self.make_product('saved-seller', 'Saved item')
        self.client.force_login(self.visitor)

        response = self.client.post(reverse('toggle_product_bookmark', args=[product.pk]))

        self.assertRedirects(response, reverse('saved_products'))
        self.assertTrue(ProductBookmark.objects.filter(user=self.visitor, product=product).exists())
        saved_response = self.client.get(reverse('saved_products'))
        self.assertEqual(saved_response.status_code, 200)
        self.assertContains(saved_response, 'Saved item')

        self.client.post(
            reverse('toggle_product_bookmark', args=[product.pk]),
            HTTP_REFERER=reverse('saved_products'),
        )
        self.assertFalse(ProductBookmark.objects.filter(user=self.visitor, product=product).exists())

    def test_bookmark_toggle_returns_json_for_ajax_requests(self):
        product = self.make_product('ajax-saved-seller', 'AJAX saved item')
        self.client.force_login(self.visitor)
        url = reverse('toggle_product_bookmark', args=[product.pk])

        saved_response = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(saved_response.status_code, 200)
        self.assertJSONEqual(saved_response.content, {
            'product_id': product.pk,
            'saved': True,
        })
        self.assertTrue(ProductBookmark.objects.filter(user=self.visitor, product=product).exists())

        unsaved_response = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(unsaved_response.status_code, 200)
        self.assertJSONEqual(unsaved_response.content, {
            'product_id': product.pk,
            'saved': False,
        })
        self.assertFalse(ProductBookmark.objects.filter(user=self.visitor, product=product).exists())

    def test_anonymous_user_cannot_bookmark_a_product(self):
        product = self.make_product('anonymous-bookmark-seller', 'Login required item')
        anonymous_client = self.client_class()

        response = anonymous_client.post(
            reverse('toggle_product_bookmark', args=[product.pk]),
        )

        self.assertRedirects(
            response,
            f'{reverse("login")}?next={reverse("toggle_product_bookmark", args=[product.pk])}',
        )
        self.assertFalse(ProductBookmark.objects.filter(product=product).exists())
