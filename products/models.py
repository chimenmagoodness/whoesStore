import uuid
import random
import string
import json
from decimal import Decimal
from django.db import models
from django.conf import settings
from django.db.models import Avg, Sum
from django.utils import timezone


def _generate_public_id():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=7))

from django.core.exceptions import ValidationError
from accounts.models import UserProfile
from products.storage import product_image_storage, product_image_url


class Product(models.Model):
    public_id = models.CharField(max_length=7, unique=True, blank=True, editable=False)
    PRODUCT_TYPES = [
        ('digital', 'Digital Download'),
        ('physical', 'Physical Product'),
        ('course', 'Course'),
    ]

    CATEGORY_CHOICES = [
        ('electronics', 'Electronics'),
        ('fashion', 'Fashion & Apparel'),
        ('home', 'Home & Garden'),
        ('beauty', 'Beauty & Personal Care'),
        ('food', 'Food & Beverages'),
        ('health', 'Health & Wellness'),
        ('sports', 'Sports & Outdoors'),
        ('books', 'Books & Media'),
        ('toys', 'Toys & Games'),
        ('automotive', 'Automotive'),
        ('art', 'Art & Crafts'),
        ('services', 'Services'),
        ('courses_tutorials', 'Courses & Tutorials'),
        ('other', 'Other'),
    ]

    CURRENCY_CHOICES = [
        ('USD', 'US Dollar'),
        ('NGN', 'Nigerian Naira'),
        ('GBP', 'British Pound'),
        ('EUR', 'Euro'),
        ('CAD', 'Canadian Dollar'),
        ('AUD', 'Australian Dollar'),
        ('ZAR', 'South African Rand'),
        ('KES', 'Kenyan Shilling'),
        ('GHS', 'Ghanaian Cedi'),
    ]

    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='products')
    title = models.CharField(max_length=200)
    description = models.TextField()
    category = models.CharField(max_length=40, choices=CATEGORY_CHOICES, default='other')
    product_type = models.CharField(max_length=20, choices=PRODUCT_TYPES, default='digital')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='USD')
    shipping_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Shipping cost for physical items")
    inventory_count = models.IntegerField(default=100, blank=True, null=True, help_text="Available stock")
    file = models.FileField(upload_to='products/', blank=True, null=True, help_text="Downloadable file for digital products")
    thumbnail = models.ImageField(upload_to='thumbnails/', storage=product_image_storage, blank=True, null=True)
    is_active = models.BooleanField(default=True)
    is_sponsored = models.BooleanField(default=False, help_text='Cached flag; updated by ad campaign lifecycle.')
    download_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Product'
        verbose_name_plural = 'Products'

    def __str__(self):
        return f"{self.title} ({self.get_product_type_display()})"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = 'prd' + _generate_public_id()[3:]
        super().save(*args, **kwargs)

    def is_free(self):
        return self.price == 0

    def is_in_stock(self):
        if self.inventory_count is None:
            return True
        return self.inventory_count > 0

    @property
    def thumbnail_url(self):
        if self.thumbnail:
            return product_image_url(self.thumbnail)
        first_image = self.images.first()
        if first_image:
            return product_image_url(first_image.image)
        return ''

    @property
    def has_active_sponsored_campaign(self):
        try:
            from payments.models import AdCampaign
            return AdCampaign.objects.filter(
                product=self, status='approved', scheduled_end__gt=__import__('django.utils.timezone', fromlist=['now']).now(),
            ).exists()
        except Exception:
            return self.is_sponsored

    def sync_sponsored_status(self):
        active = self.has_active_sponsored_campaign
        if self.is_sponsored != active:
            self.is_sponsored = active
            self.save(update_fields=['is_sponsored'])
        return active

    def is_physical(self):
        return self.product_type == 'physical'

    def is_course(self):
        return self.product_type == 'course'

    def total_price_with_shipping(self):
        if self.is_physical():
            return self.price + self.shipping_fee
        return self.price

    def price_in_cents(self):
        return int(self.total_price_with_shipping() * 100)

    def total_revenue(self):
        result = self.orders.filter(is_paid=True).aggregate(total=Sum('amount_paid'))
        return result['total'] or 0

    def sales_count(self):
        return self.orders.filter(is_paid=True).count()

    def average_rating(self):
        avg = self.reviews.aggregate(avg=Avg('rating'))['avg']
        return round(avg, 1) if avg else 0.0

    def review_count(self):
        return self.reviews.count()

    def rating_breakdown(self):
        total = self.review_count()
        if not total:
            return {s: {'count': 0, 'pct': 0} for s in range(5, 0, -1)}
        breakdown = {}
        for star in range(5, 0, -1):
            cnt = self.reviews.filter(rating=star).count()
            breakdown[star] = {
                'count': cnt,
                'pct': int((cnt / total) * 100)
            }
        return breakdown


class Order(models.Model):
    public_id = models.CharField(max_length=7, unique=True, blank=True, editable=False)
    FULFILLMENT_CHOICES = [
        ('unfulfilled', 'Unfulfilled'),
        ('processing', 'Processing'),
        ('shipped', 'Shipped'),
        ('out_for_delivery', 'Out for delivery'),
        ('delivered', 'Delivered'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='orders')
    buyer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='product_orders')
    buyer_email = models.EmailField()
    buyer_name = models.CharField(max_length=200)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    coupon = models.ForeignKey('Coupon', on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    currency = models.CharField(max_length=10, default='USD')
    stripe_session_id = models.CharField(max_length=300, blank=True)
    is_paid = models.BooleanField(default=False)
    download_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    download_count = models.PositiveIntegerField(default=0)

    # Shipping information for physical products
    shipping_address = models.TextField(blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    shipping_state = models.CharField(max_length=100, blank=True)
    shipping_zip = models.CharField(max_length=20, blank=True)
    shipping_country = models.CharField(max_length=100, blank=True, default='US')
    fulfillment_status = models.CharField(max_length=20, choices=FULFILLMENT_CHOICES, default='unfulfilled')
    seller_seen = models.BooleanField(default=False)
    tracking_number = models.CharField(max_length=100, blank=True)
    tracking_carrier = models.CharField(max_length=50, blank=True)
    tracking_url = models.URLField(blank=True)
    carrier = models.CharField(max_length=60, blank=True)
    STATUS_CHOICES = [
        ('pending', 'Order placed'),
        ('paid', 'Payment confirmed'),
        ('processing', 'Processing'),
        ('shipped', 'Shipped'),
        ('out_for_delivery', 'Out for delivery'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    paid_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Order'
        verbose_name_plural = 'Orders'

    def __str__(self):
        return f"Order #{self.pk} — {self.product.title} by {self.buyer_email}"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = 'ord' + _generate_public_id()[3:]
        super().save(*args, **kwargs)

    def invoice_number(self):
        return f"INV-{self.created_at.strftime('%Y%m')}-{self.id:04d}"

    @property
    def display_currency(self):
        return self.currency or 'USD'

    @property
    def total_amount(self):
        return self.amount_paid

    def is_physical(self):
        return self.product.is_physical()


class Review(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviews')
    reviewer_name = models.CharField(max_length=150)
    reviewer_email = models.EmailField()
    rating = models.PositiveSmallIntegerField(default=5, choices=[(i, str(i)) for i in range(1, 6)])
    title = models.CharField(max_length=200, blank=True)
    comment = models.TextField()
    is_verified_purchase = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=False)
    is_reported = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Review'
        verbose_name_plural = 'Reviews'

    def __str__(self):
        return f"{self.rating}★ Review for {self.product.title} by {self.reviewer_name}"


class CustomInvoice(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('sent', 'Sent'),
        ('paid', 'Paid'),
        ('cancelled', 'Cancelled'),
    ]

    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='custom_invoices')
    invoice_number = models.CharField(max_length=50)
    issue_date = models.DateField()
    due_date = models.DateField()

    seller_name = models.CharField(max_length=200)
    seller_email = models.EmailField()
    seller_address = models.TextField(blank=True)
    seller_tax_id = models.CharField(max_length=100, blank=True)

    client_name = models.CharField(max_length=200)
    client_email = models.EmailField()
    client_address = models.TextField(blank=True)
    client_company = models.CharField(max_length=200, blank=True)

    items_json = models.TextField(default='[]', help_text="JSON array of line items")
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    currency = models.CharField(max_length=10, default='USD')
    notes = models.TextField(blank=True)
    payment_terms = models.CharField(max_length=200, blank=True, default='Due on receipt')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='paid')
    payment_reference = models.CharField(max_length=120, blank=True)
    bank_account_name = models.CharField(max_length=160, blank=True)
    bank_account_number = models.CharField(max_length=80, blank=True)
    bank_iban = models.CharField(max_length=80, blank=True)
    bank_name = models.CharField(max_length=120, blank=True)
    bank_routing_code = models.CharField(max_length=80, blank=True)
    bank_swift_code = models.CharField(max_length=20, blank=True)
    payment_date = models.DateField(null=True, blank=True)
    payment_method = models.CharField(max_length=80, blank=True)
    payment_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Custom Invoice'
        verbose_name_plural = 'Custom Invoices'

    def __str__(self):
        return f"{self.invoice_number} - {self.client_name} (${self.total_amount})"

    def parsed_items(self):
        try:
            return json.loads(self.items_json)
        except Exception:
            return []


class Coupon(models.Model):
    DISCOUNT_PERCENT = 'percent'
    DISCOUNT_FIXED = 'fixed'
    DISCOUNT_CHOICES = [(DISCOUNT_PERCENT, 'Percentage'), (DISCOUNT_FIXED, 'Fixed amount')]
    profile = models.ForeignKey('accounts.UserProfile', on_delete=models.CASCADE, related_name='coupons')
    code = models.CharField(max_length=40)
    discount_type = models.CharField(max_length=10, choices=DISCOUNT_CHOICES)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    usage_count = models.PositiveIntegerField(default=0)
    minimum_purchase = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    currency = models.CharField(max_length=3, choices=Product.CURRENCY_CHOICES, default='USD')
    created_at = models.DateTimeField(auto_now_add=True)
    products = models.ManyToManyField('Product', blank=True, related_name='coupons')

    def __str__(self):
        return self.code

    def calculate_discount(self, product, amount):
        if not self.is_active:
            return None
        now = timezone.now()
        if self.starts_at and now < self.starts_at:
            return None
        if self.expires_at and now > self.expires_at:
            return None
        if self.max_uses is not None and self.usage_count >= self.max_uses:
            return None
        if amount < self.minimum_purchase:
            return None
        if self.products.exists() and not self.products.filter(pk=product.pk).exists():
            return None
        if self.discount_type == self.DISCOUNT_PERCENT:
            return (amount * self.discount_value / 100).quantize(Decimal('0.01'))
        if self.discount_value > amount:
            return None
        return self.discount_value

class CouponUsage(models.Model):
    coupon = models.ForeignKey(Coupon, on_delete=models.CASCADE, related_name='usages')
    order = models.ForeignKey('Order', on_delete=models.CASCADE, related_name='coupon_usages')
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2)
    used_at = models.DateTimeField(auto_now_add=True)


class HomeTestimonialSelection(models.Model):
    seller_ids = models.JSONField(default=list, blank=True)
    buyer_ids = models.JSONField(default=list, blank=True)
    refreshed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Home testimonial selection'
        verbose_name_plural = 'Home testimonial selection'

    @classmethod
    def current(cls):
        selection, _created = cls.objects.get_or_create(pk=1)
        return selection

    def __str__(self):
        return 'Home testimonial selection'

class Testimonial(models.Model):
    profile = models.ForeignKey('accounts.UserProfile', on_delete=models.CASCADE, related_name='testimonials', null=True, blank=True)
    author_name = models.CharField(max_length=120)
    author_title = models.CharField(max_length=120, blank=True)
    quote = models.TextField(max_length=1200)
    is_public = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', '-created_at']

    def __str__(self):
        return f"{self.author_name}: {self.quote[:50]}"


class OrderItem(models.Model):
    order = models.ForeignKey('Order', on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey('Product', on_delete=models.PROTECT, related_name='order_items')
    color = models.CharField(max_length=60, blank=True)
    size = models.CharField(max_length=60, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name='order_item_quantity_positive'),
        ]

    def __str__(self):
        return f"{self.product.title} x{self.quantity}"


class ProductBookmark(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='bookmarked_products')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='bookmarks')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')

    def __str__(self):
        return f"{self.user} bookmarked {self.product.title}"


class ProductOption(models.Model):
    class Kind(models.TextChoices):
        COLOR = 'color', 'Color'
        SIZE = 'size', 'Size'

    OPTION_KINDS = Kind.choices
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='options')
    kind = models.CharField(max_length=10, choices=OPTION_KINDS)
    label = models.CharField(max_length=60)
    color_hex = models.CharField(max_length=7, blank=True)
    stock = models.PositiveIntegerField(null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['kind', 'position', 'id']
        unique_together = ('product', 'kind', 'label')

    def __str__(self):
        return f"{self.product.title} - {self.label}"


class ProductSearchEvent(models.Model):
    query = models.CharField(max_length=200, blank=True)
    session_key = models.CharField(max_length=40, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.query


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='product-images/', storage=product_image_storage)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'pk']

    def __str__(self):
        return f'Image {self.position + 1} for {self.product.title}'

    @property
    def optimized_url(self):
        return product_image_url(self.image)

    def save(self, *args, **kwargs):
        if not self.pk and self.product_id:
            existing = ProductImage.objects.filter(product_id=self.product_id).count()
            cover = 1 if self.product.thumbnail else 0
            if existing + cover >= 4:
                raise ValidationError('A product can have up to 4 images total.')
        super().save(*args, **kwargs)
